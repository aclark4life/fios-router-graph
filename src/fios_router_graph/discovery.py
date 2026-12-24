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
