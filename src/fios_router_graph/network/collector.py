"""Turning readings from the router and the network into documents.

Network I/O lives in fios_router_graph.router and .discovery; this module
decides what to store, so it can be tested without a network.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime

from django.utils import timezone

from fios_router_graph.router import Router, RouterError

from .models import TrafficSample

log = logging.getLogger(__name__)

# The router updates its admin API counters only every 15-30 s, so polling it
# faster gains nothing. Its UPnP counters are 32-bit and can wrap in under a
# minute on a busy link, so those are read more often.
ROUTER_SAMPLE_SECONDS = 30
UPNP_SAMPLE_SECONDS = 10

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
        return TrafficSample(ts=ts or timezone.now(), iface=iface, rx=drx, tx=dtx)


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
