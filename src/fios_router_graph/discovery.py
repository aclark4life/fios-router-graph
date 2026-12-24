"""Finding things out about the local network, without Django.

- The default gateway and this host's LAN interface.
- Byte counters: this host's interfaces (psutil) and the router's WAN over
  UPnP (for when there's no router admin password).
- Devices: an ARP sweep of the subnet, then names from mDNS, UPnP (SSDP) and
  reverse DNS, and vendors from the IEEE OUI list.

Works on Linux and macOS; the gateway and ARP table are read differently on each.
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import socket
import struct
import subprocess
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass

import psutil
import requests

log = logging.getLogger(__name__)

DEFAULT_OUI_FILE = "/usr/share/ieee-data/oui.txt"  # Debian/Ubuntu: apt install ieee-data
WAN_SERVICE = "urn:schemas-upnp-org:service:WANCommonInterfaceConfig:1"
GATEWAY_DEVICE = "urn:schemas-upnp-org:device:InternetGatewayDevice:1"
UPNP_RETRY_SECONDS = 300


def normalize_mac(mac: str) -> str:
    """Lowercase, two digits per byte: macOS prints 0a:1:2:... as a:1:2:..."""
    return ":".join(part.zfill(2) for part in mac.lower().split(":"))


# ---------------------------------------------------------------- this host


@dataclass
class Lan:
    iface: str
    gateway: str
    ip: str
    mac: str
    network: ipaddress.IPv4Network


def default_route() -> tuple[str, str]:
    """Return (interface, gateway) of the default IPv4 route."""
    if sys.platform == "darwin":
        out = subprocess.run(
            ["route", "-n", "get", "default"], capture_output=True, text=True, check=True
        ).stdout
        fields = dict(re.findall(r"^\s*(\w+):\s*(\S+)", out, re.M))
        return fields["interface"], fields["gateway"]
    with open("/proc/net/route") as f:
        for line in f.readlines()[1:]:
            iface, dest, gw = line.split()[:3]
            if dest == "00000000":
                return iface, socket.inet_ntoa(struct.pack("<I", int(gw, 16)))
    raise RuntimeError("no default route")


def find_lan(iface: str | None = None) -> Lan:
    """Describe the LAN: the default route's interface unless `iface` is given."""
    route_iface, gateway = default_route()
    iface = iface or route_iface
    ip = mac = netmask = None
    for addr in psutil.net_if_addrs()[iface]:
        if addr.family == socket.AF_INET:
            ip, netmask = addr.address, addr.netmask
        elif addr.family == psutil.AF_LINK:
            mac = normalize_mac(addr.address.replace("-", ":"))
    if not ip:
        raise RuntimeError(f"{iface} has no IPv4 address")
    network = ipaddress.ip_network(f"{ip}/{netmask}", strict=False)
    return Lan(iface=iface, gateway=gateway, ip=ip, mac=mac, network=network)


def iface_counters(iface: str) -> tuple[int, int] | None:
    """Return (bytes received, bytes sent) on one of this host's interfaces."""
    counters = psutil.net_io_counters(pernic=True).get(iface)
    return (counters.bytes_recv, counters.bytes_sent) if counters else None


# ---------------------------------------------------------------- UPnP WAN counters


def soap(url: str, service: str, action: str) -> dict[str, str]:
    """Call a UPnP action with no arguments; return its New* output values."""
    body = (
        '<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
        's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
        f'<u:{action} xmlns:u="{service}"/></s:Body></s:Envelope>'
    )
    response = requests.post(
        url,
        data=body,
        headers={
            "Content-Type": 'text/xml; charset="utf-8"',
            "SOAPAction": f'"{service}#{action}"',
        },
        timeout=5,
    )
    response.raise_for_status()
    return parse_soap(response.content)


def parse_soap(content: bytes) -> dict[str, str]:
    root = ET.fromstring(content)
    return {
        el.tag.split("}")[-1]: el.text for el in root.iter() if el.tag.split("}")[-1][:3] == "New"
    }


class UpnpWan:
    """The router's WAN byte counters over UPnP.

    They're 32-bit and wrap at 4 GiB, so read them often. The router's
    control URL is found by SSDP; if that fails, try again in 5 minutes.
    """

    def __init__(self, gateway: str):
        self.gateway = gateway
        self.url: str | None = None
        self.retry_at = 0.0

    def find(self) -> str | None:
        for location in ssdp_search(GATEWAY_DEVICE, 3):
            if urllib.parse.urlparse(location).hostname != self.gateway:
                continue
            try:
                root = ET.fromstring(requests.get(location, timeout=5).content)
            except (requests.RequestException, ET.ParseError):
                continue
            for svc in root.iter():
                if svc.tag.endswith("service") and svc.findtext("{*}serviceType") == WAN_SERVICE:
                    return urllib.parse.urljoin(location, svc.findtext("{*}controlURL"))
        return None

    def counters(self) -> tuple[int, int] | None:
        """Return (rx, tx) for the WAN, or None if the router can't be reached."""
        if not self.url:
            if time.monotonic() < self.retry_at:
                return None
            self.url = self.find()
            if not self.url:
                self.retry_at = time.monotonic() + UPNP_RETRY_SECONDS
                log.warning("router UPnP WAN counters not found; retrying in 5 minutes")
                return None
            log.info("router UPnP WAN counters at %s", self.url)
        try:
            rx = soap(self.url, WAN_SERVICE, "GetTotalBytesReceived")["NewTotalBytesReceived"]
            tx = soap(self.url, WAN_SERVICE, "GetTotalBytesSent")["NewTotalBytesSent"]
            return int(rx), int(tx)
        except (requests.RequestException, KeyError, ValueError, ET.ParseError) as e:
            log.warning("router UPnP WAN counters: %s", e)
            self.url = None
            return None


# ---------------------------------------------------------------- SSDP


def ssdp_search(target: str = "ssdp:all", wait: int = 3) -> list[str]:
    """Return the LOCATION URLs that answer an SSDP M-SEARCH within `wait` seconds."""
    msg = (
        "M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n"
        f'MAN: "ssdp:discover"\r\nMX: {wait - 1}\r\nST: {target}\r\n\r\n'
    ).encode()
    locations = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(0.5)
        s.sendto(msg, ("239.255.255.250", 1900))
        end = time.monotonic() + wait
        while time.monotonic() < end:
            try:
                data, _ = s.recvfrom(4096)
            except TimeoutError:
                continue
            m = re.search(rb"(?im)^location:\s*(\S+)", data)
            if m and m.group(1).decode() not in locations:
                locations.append(m.group(1).decode())
    return locations


# ---------------------------------------------------------------- devices: ARP


def probe(network: ipaddress.IPv4Network, own_ip: str, settle: float = 10) -> None:
    """Make the kernel ARP every address in the subnet.

    A UDP datagram to the discard port is enough for the kernel to resolve
    each address; no raw sockets or root needed. Then wait `settle` seconds
    for the answers (and on Linux, for stale entries to be rechecked).
    """
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        for host in network.hosts():
            if str(host) != own_ip:
                try:
                    s.sendto(b"", (str(host), 9))
                except OSError:
                    pass
    time.sleep(settle)


def neighbors(iface: str) -> dict[str, str]:
    """Return {ip: mac} for the neighbors that answered ARP on `iface`."""
    if sys.platform == "darwin":
        out = subprocess.run(["arp", "-an"], capture_output=True, text=True, check=True).stdout
        return parse_arp(out, iface)
    out = subprocess.run(
        ["ip", "-4", "-j", "neigh", "show", "dev", iface],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return parse_ip_neigh(out)


def parse_ip_neigh(out: str) -> dict[str, str]:
    """Parse Linux `ip -j neigh`, keeping entries the kernel has confirmed reachable."""
    found = {}
    for n in json.loads(out or "[]"):
        state = n.get("state", [])
        if n.get("lladdr") and ("REACHABLE" in state or "PERMANENT" in state):
            found[n["dst"]] = normalize_mac(n["lladdr"])
    return found


def parse_arp(out: str, iface: str) -> dict[str, str]:
    """Parse macOS `arp -an`. It has no reachability state, so entries may be
    up to its cache lifetime (20 minutes) old."""
    found = {}
    for m in re.finditer(r"\(([\d.]+)\) at ([0-9a-f:]+) on (\S+)", out, re.I):
        ip, mac, on = m.groups()
        if on == iface and mac != "ff:ff:ff:ff:ff:ff":
            found[ip] = normalize_mac(mac)
    return found


# ---------------------------------------------------------------- devices: vendors


def load_oui(path: str = DEFAULT_OUI_FILE) -> dict[str, str]:
    """Return {"aa:bb:cc": vendor} from the IEEE OUI list, or {} if it's missing."""
    vendors = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                m = re.match(r"^([0-9A-F]{2})-([0-9A-F]{2})-([0-9A-F]{2})\s+\(hex\)\s+(.+)", line)
                if m:
                    vendors[":".join(m.group(1, 2, 3)).lower()] = m.group(4).strip()
    except OSError:
        log.warning("no OUI list at %s, so no vendors (Debian: apt install ieee-data)", path)
    return vendors


def vendor_for(mac: str, vendors: dict[str, str]) -> str:
    # The "locally administered" bit: a made-up (often randomized) address
    # that belongs to no vendor.
    if int(mac[:2], 16) & 2:
        return "Private address"
    return vendors.get(mac[:8], "")


# ---------------------------------------------------------------- devices: names


def upnp_names() -> dict[str, str]:
    """Return {ip: "friendlyName (modelName)"} for devices that answer SSDP."""
    names = {}
    for location in ssdp_search():
        ip = urllib.parse.urlparse(location).hostname
        if ip in names:
            continue
        try:
            root = ET.fromstring(requests.get(location, timeout=3).content)
        except (requests.RequestException, ET.ParseError):
            continue
        name = root.findtext(".//{*}device/{*}friendlyName")
        model = root.findtext(".//{*}device/{*}modelName")
        # Wi-Fi Alliance (WPS) descriptions name the protocol, not the device.
        if name and "WFADevice" not in (root.findtext(".//{*}device/{*}deviceType") or ""):
            names[ip] = name if not model or model in name else f"{name} ({model})"
    return names


def dns_encode(name: str) -> bytes:
    return b"".join(bytes([len(p)]) + p.encode() for p in name.split(".")) + b"\0"


def dns_read_name(data: bytes, off: int) -> tuple[str, int]:
    """Read a (possibly compressed) DNS name at `off`; return it and the offset after it."""
    labels, jumped, end = [], False, off
    for _ in range(64):
        n = data[off]
        if n == 0:
            off += 1
            break
        if n & 0xC0 == 0xC0:  # a pointer to a name earlier in the packet
            if not jumped:
                end = off + 2
            off = struct.unpack("!H", data[off : off + 2])[0] & 0x3FFF
            jumped = True
            continue
        labels.append(data[off + 1 : off + 1 + n].decode(errors="replace"))
        off += 1 + n
    return ".".join(labels), (end if jumped else off)


def ptr_answers(data: bytes) -> dict[str, str]:
    """Return {query name: PTR target} from a DNS response packet."""
    qd, an = struct.unpack("!4xHH", data[:8])
    off = 12
    for _ in range(qd):
        _, off = dns_read_name(data, off)
        off += 4
    out = {}
    for _ in range(an):
        name, off = dns_read_name(data, off)
        rtype, _, _, rdlen = struct.unpack("!HHIH", data[off : off + 10])
        off += 10
        if rtype == 12:  # PTR
            out[name.lower()] = dns_read_name(data, off)[0]
        off += rdlen
    return out


def mdns_names(ips) -> dict[str, str]:
    """Ask the mDNS group for each address's .local name.

    Sends one reverse (PTR) query per address from an ordinary socket, which
    devices answer by unicast ("legacy unicast" queries), and collects
    answers for 3 seconds.
    """
    want = {ipaddress.ip_address(ip).reverse_pointer: ip for ip in ips}
    names = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(0.3)
        for i, rev in enumerate(want):
            header = struct.pack("!HHHHHH", i, 0, 1, 0, 0, 0)
            s.sendto(header + dns_encode(rev) + struct.pack("!HH", 12, 1), ("224.0.0.251", 5353))
        end = time.monotonic() + 3
        while time.monotonic() < end:
            try:
                data, _ = s.recvfrom(4096)
                answers = ptr_answers(data)
            except TimeoutError:
                continue
            except (IndexError, struct.error):
                continue  # a malformed packet
            for rev, target in answers.items():
                if rev in want:
                    names[want[rev]] = target.removesuffix(".")
    return names


def dns_name(ip: str) -> str | None:
    """Reverse DNS, ignoring systemd-resolved's made-up "_gateway"."""
    try:
        name = socket.gethostbyaddr(ip)[0]
    except OSError:
        return None
    return None if name in ("_gateway", ip) else name
