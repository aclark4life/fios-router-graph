"""Turning readings from the router and the network into documents.

Network I/O lives in fios_router_graph.router and .discovery; this module
decides what to store, so it can be tested without a network.
"""

from __future__ import annotations

import ipaddress
import logging
import socket
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from django.db.models import Q
from django.utils import timezone

from fios_router_graph import discovery
from fios_router_graph.discovery import Lan
from fios_router_graph.router import Router, RouterDevice, RouterError

from .models import Device, DeviceNames, DeviceSample, Scan, TrafficSample

log = logging.getLogger(__name__)

# The router updates its admin API counters only every 15-30 s, so polling it
# faster gains nothing. Its UPnP counters are 32-bit and can wrap in under a
# minute on a busy link, so those are read more often.
ROUTER_SAMPLE_SECONDS = 30
UPNP_SAMPLE_SECONDS = 10
SCAN_SECONDS = 300

# The router lists every device it has ever seen. One that hasn't been
# online for this long is forgotten, history and all, until it's back.
FORGET_AFTER = timedelta(hours=24)

# A 32-bit UPnP counter that "wrapped" to a rate above this didn't wrap:
# the router rebooted and reset it.
MAX_WAN_BPS = 2.5e9


class TrafficRecorder:
    """Turn running byte counters into byte counts per sample.

    Counters only ever go up (until they wrap or reset), so each sample
    stores the difference from the previous reading of the same counter.
    """

    def __init__(self):
        # (iface, source) -> (time, rx, tx) of the previous reading
        self.previous: dict[tuple[str, str], tuple[float, int, int]] = {}

    def record(
        self,
        iface: str,
        now: float,
        rx: int,
        tx: int,
        *,
        max_gap: float,
        wrap: int | None = None,
        source: str = "",
        ts: datetime | None = None,
    ) -> TrafficSample | None:
        """Return a sample of the bytes since the previous reading, or None.

        `now` is time.monotonic(); `ts` is the sample's timestamp (default:
        the current time). A counter is keyed by iface and source, because
        the router API and UPnP count the WAN differently.

        No sample is returned for the first reading, after a gap longer than
        `max_gap` seconds (rather than lump the gap's traffic into one
        sample), or when a counter went backward (a reset).
        """
        key = (iface, source)
        previous = self.previous.get(key)
        self.previous[key] = (now, rx, tx)
        if previous is None or now - previous[0] > max_gap:
            return None
        seconds = now - previous[0]
        drx, dtx = rx - previous[1], tx - previous[2]
        if wrap:
            drx %= wrap
            dtx %= wrap
            if seconds <= 0 or max(drx, dtx) * 8 / seconds > MAX_WAN_BPS:
                return None
        elif drx < 0 or dtx < 0:
            return None
        return TrafficSample(ts=ts or timezone.now(), iface=iface, rx=drx, tx=dtx, seconds=seconds)


class Sampler:
    """Read every counter once per call to sample(); store the differences.

    Prefers the router's admin API (WAN and every LAN segment). Without it,
    falls back to the WAN counters over UPnP. Also counts this host's LAN
    interface.
    """

    def __init__(self, lan_iface: str, router: Router | None, upnp, iface_counters):
        self.lan_iface = lan_iface
        self.router = router
        self.upnp = upnp
        self.iface_counters = iface_counters
        self.recorder = TrafficRecorder()
        self.source: str | None = None  # "router", "upnp" or None (nothing reachable)
        self.interval = UPNP_SAMPLE_SECONDS

    def sample(self) -> list[TrafficSample]:
        samples = []
        counters = None
        if self.router:
            try:
                counters = self.router.counters()
            except (RouterError, OSError, ValueError) as e:
                log.warning("router counters: %s", e)
        if counters:
            self.source, self.interval = "router", ROUTER_SAMPLE_SECONDS
            now = time.monotonic()
            for iface, (rx, tx) in counters.items():
                samples.append(self._record(iface, now, rx, tx, source="router"))
        else:
            wan = self.upnp.counters() if self.upnp else None
            self.source = "upnp" if wan else None
            self.interval = UPNP_SAMPLE_SECONDS
            if wan:
                samples.append(
                    self._record("wan", time.monotonic(), *wan, wrap=2**32, source="upnp")
                )
        if host := self.iface_counters(self.lan_iface):
            samples.append(self._record(self.lan_iface, time.monotonic(), *host))
        samples = [s for s in samples if s is not None]
        if samples:
            TrafficSample.objects.bulk_create(samples)
        return samples

    def _record(self, iface, now, rx, tx, **kwargs):
        return self.recorder.record(iface, now, rx, tx, max_gap=3 * self.interval, **kwargs)


# ---------------------------------------------------------------- device scans


@dataclass
class ScanResult:
    """Everything one scan learned, keyed by IP address except `router`."""

    found: dict[str, str]  # ip -> mac, devices that answered ARP (and this host)
    router: dict[str, RouterDevice] = field(default_factory=dict)  # mac -> what the router says
    mdns: dict[str, str] = field(default_factory=dict)
    upnp: dict[str, str] = field(default_factory=dict)
    dns: dict[str, str] = field(default_factory=dict)


class Scanner:
    def __init__(self, lan: Lan, router: Router | None, vendors: dict[str, str]):
        self.lan = lan
        self.router = router
        self.vendors = vendors

    def gather(self) -> ScanResult:
        """Probe the network. Takes about 20 s, mostly waiting for answers."""
        lan = self.lan
        discovery.probe(lan.network, lan.ip)
        found = discovery.neighbors(lan.iface)
        found[lan.ip] = lan.mac
        result = ScanResult(found=found)
        if self.router:
            try:
                result.router = self.router.devices()
            except (RouterError, OSError, ValueError) as e:
                log.warning("router devices: %s", e)
        result.mdns = discovery.mdns_names(found)
        result.upnp = discovery.upnp_names()
        for ip in found:
            name = socket.gethostname() if ip == lan.ip else discovery.dns_name(ip)
            if name:
                result.dns[ip] = name
        return result

    def scan(self) -> int:
        result = self.gather()
        online = record_scan(timezone.now(), self.lan.network, result, self.vendors)
        log.info(
            "scan: %d devices online (%d answered ARP, %d known to the router)",
            online,
            len(result.found),
            len(result.router),
        )
        return online


def record_scan(
    ts: datetime, network: ipaddress.IPv4Network, result: ScanResult, vendors: dict[str, str]
) -> int:
    """Update each device, add the scan to the history and forget devices
    gone for FORGET_AFTER. Return how many are online."""
    seen = {mac: ip for ip, mac in result.found.items()}
    macs = sorted(seen.keys() | result.router.keys())
    devices = {d.mac: d for d in Device.objects.filter(mac__in=macs)}
    samples = []
    online = 0
    for mac in macs:
        r = result.router.get(mac)
        ip = seen.get(mac) or (r.ip if r else None)
        # On the LAN, answering ARP is the truth: the router keeps stale entries
        # "connected", like an old adapter at an address another device now
        # answers. Trust the router for Wi-Fi clients it reports a signal for
        # (phones asleep may skip ARP) and for the guest network, which ARP
        # can't reach.
        on_lan = ip is not None and ipaddress.ip_address(ip) in network
        up = mac in seen or bool(
            r and r.online and ip not in result.found and (not on_lan or r.rssi is not None)
        )
        online += up

        device = devices.get(mac)
        if device is None:
            if not up:
                continue  # only on the router's list: not a device until it's online
            device = Device(mac=mac, first_seen=ts)
        if up or not device.ip:
            device.ip = ip
        device.vendor = discovery.vendor_for(mac, vendors)
        # Keep names we learned before: a device that doesn't answer mDNS
        # this time hasn't changed its name.
        names = device.names or DeviceNames()
        if mac in seen:
            for source, found_names in (
                ("mdns", result.mdns),
                ("upnp", result.upnp),
                ("dns", result.dns),
            ):
                if name := found_names.get(ip):
                    setattr(names, source, name)
        if r and r.name:
            names.router = r.name
        device.names = names
        if r and r.connection:
            device.connection = r.connection
        device.rssi = r.rssi if r else None
        device.rate = (r.rate if r else None) or ""
        if up:
            device.last_seen = ts
        device.save()

        wifi = r if up and r else None
        samples.append(
            DeviceSample(
                ts=ts,
                mac=mac,
                online=up,
                airtime=wifi and wifi.airtime,
                rssi=wifi and wifi.rssi,
                rate=wifi and wifi.rate_mbps,
            )
        )
    DeviceSample.objects.bulk_create(samples)
    Scan.objects.create(ts=ts, online=online)
    forget(ts - FORGET_AFTER)
    return online


def forget(before: datetime) -> None:
    """Delete devices last seen before `before`, and their history."""
    gone = Device.objects.filter(Q(last_seen__lt=before) | Q(last_seen__isnull=True))
    macs = list(gone.values_list("mac", flat=True))
    if macs:
        DeviceSample.objects.filter(mac__in=macs).delete()
        gone.delete()
        log.info("forgot %d devices not seen since %s: %s", len(macs), before, ", ".join(macs))
