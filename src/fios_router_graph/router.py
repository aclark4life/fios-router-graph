"""Client for a Verizon Fios router's web admin API (https://<router>/api).

The router has no SNMP, but its admin web pages are built on a JSON API that
reports per-segment byte counters (/api/network) and every device it knows
(/api/devices). Reading them needs the admin password.

Logging in takes two requests: the first, without a password, fails with 401
and a salt; the second sends sha512(password + salt). The session is then a
cookie, plus an XSRF-TOKEN cookie that must be echoed in a header.

The router allows only 5 admin sessions at once (idle ones expire after
10 minutes) and locks out repeated failed logins, so this client logs out
when done and waits 10 minutes after a failed login before trying again.

The parse_* functions turn the API's JSON into plain objects. They're
separate so they can be tested without a router.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from dataclasses import dataclass

import requests
import urllib3

log = logging.getLogger(__name__)

LOGIN_RETRY_SECONDS = 600
TIMEOUT = 10

# /api/devices connectionType -> how the device is connected.
CONNECTION_TYPES = {0: "Ethernet", 2: "Coax", 5: "Wi-Fi", 6: "Guest Wi-Fi"}

# /api/network entry name -> our interface name.
SEGMENTS = [
    (r"Broadband Connection.*", "wan"),
    (r"2\.4GHz Wireless.*", "wifi-2.4"),
    (r"5\.0GHz Wireless.*", "wifi-5"),
    (r"Ethernet", "ethernet"),
    (r"Coax", "coax"),
]

# Names the router makes up when a device didn't send one.
PLACEHOLDER_NAME = re.compile(r"new-host(-\d+)?|[\d.]+")


class RouterError(Exception):
    pass


class LoginError(RouterError):
    pass


@dataclass
class RouterDevice:
    mac: str
    online: bool
    ip: str | None = None
    name: str | None = None
    connection: str | None = None  # "Ethernet", "Wi-Fi 5 GHz", ...
    rate: str | None = None  # link rate as the router shows it, "866 Mbps"
    # Wi-Fi only, and only while connected:
    rssi: int | None = None  # signal, dBm
    rate_mbps: float | None = None
    airtime: float | None = None  # share of the radio's airtime, in percent


def parse_counters(network: list[dict]) -> dict[str, tuple[int, int]]:
    """Return {iface: (rx, tx)} from /api/network.

    rx is always traffic toward the home: for the WAN that's what the router
    received, but for a LAN segment it's what the router sent to its devices.
    """
    out = {}
    for entry in network:
        for pattern, iface in SEGMENTS:
            if re.fullmatch(pattern, entry.get("name", "")):
                rx, tx = int(entry.get("rxBytes", 0)), int(entry.get("txBytes", 0))
                out[iface] = (rx, tx) if iface == "wan" else (tx, rx)
                break
    return out


def parse_devices(devices: list[dict]) -> dict[str, RouterDevice]:
    """Return {mac: RouterDevice} from /api/devices."""
    out = {}
    for d in devices:
        mac = d.get("mac", "").lower()
        if not re.fullmatch(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}", mac):
            continue
        connection = CONNECTION_TYPES.get(d.get("connectionType"), "")
        if "Wi-Fi" in connection and d.get("frequency"):
            connection += f" {d['frequency']} GHz"
        name = d.get("name") or ""
        if PLACEHOLDER_NAME.fullmatch(name):
            name = ""
        online = bool(d.get("status"))
        wifi = "Wi-Fi" in connection and online
        rate = str((d.get("modulationRate") if wifi else d.get("linkSpeed")) or "")
        if rate.isdigit():
            rate += " Mbps"
        device = RouterDevice(
            mac=mac,
            online=online,
            ip=d.get("ipAddress") or None,
            name=name or None,
            connection=connection or None,
            rate=rate or None,
        )
        if wifi:
            device.rssi = d.get("rssi") or None
            if m := re.match(r"[\d.]+", rate):
                device.rate_mbps = float(m.group())
            # The router keeps the last 20 readings of each client's share of
            # airtime, comma-separated; their mean is steadier than one reading.
            raw = str(d.get("sampleAirtimeAllocation", ""))
            try:
                readings = [float(v) for v in raw.split(",") if v]
            except ValueError:
                readings = []
            if readings:
                device.airtime = sum(readings) / len(readings)
        out[mac] = device
    return out


class Router:
    """A logged-in session with the router's admin API. Safe to share between threads."""

    def __init__(self, host: str, password: str, session_factory=requests.Session):
        self.base = f"https://{host}"
        self.password = password
        # A fresh session (cookie jar) for each login. Tests pass a factory
        # whose sessions talk to a fake router.
        self.session_factory = session_factory
        self.session: requests.Session | None = None
        self.retry_at = 0.0
        self.lock = threading.Lock()

    # ---------------------------------------------------------------- HTTP

    def _call(self, path: str, data: dict | None = None):
        headers = {}
        if token := self.session.cookies.get("XSRF-TOKEN"):
            headers["X-XSRF-TOKEN"] = token
        response = self.session.request(
            "POST" if data is not None else "GET",
            self.base + path,
            json=data,
            headers=headers,
            timeout=TIMEOUT,
            # The router's certificate is self-signed.
            verify=False,
        )
        response.raise_for_status()
        return response.json() if response.content else None

    def _login(self) -> None:
        self.session = self.session_factory()
        response = self.session.get(self.base + "/api/login", timeout=TIMEOUT, verify=False)
        if response.ok:
            return  # still logged in
        if response.status_code != 401:
            response.raise_for_status()
        salt = response.json()["passwordSalt"]
        digest = hashlib.sha512((self.password + salt).encode()).hexdigest()
        try:
            self._call("/api/login", {"password": digest})
        except requests.HTTPError as e:
            self.session = None
            self.retry_at = time.monotonic() + LOGIN_RETRY_SECONDS
            try:
                body = e.response.json()
                info = {k: body[k] for k in ("error", "denyState", "denyTimeout") if k in body}
            except ValueError:
                info = {}
            raise LoginError(
                f"router login failed ({e.response.status_code} {info}); "
                f"not retrying for {LOGIN_RETRY_SECONDS // 60} minutes"
            ) from e
        log.info("logged in to the router admin API")

    def get(self, path: str):
        """GET an API path, logging in first if needed and again if the session expired."""
        with self.lock:
            if time.monotonic() < self.retry_at:
                raise LoginError("router login disabled after a recent failure")
            if self.session is None:
                self._login()
            try:
                return self._call(path)
            except requests.HTTPError as e:
                if e.response.status_code != 401:
                    raise
            self._login()
            return self._call(path)

    def logout(self) -> None:
        """End the session, so it doesn't hold one of the router's 5."""
        with self.lock:
            if self.session is not None:
                try:
                    self._call("/api/logout")
                except requests.RequestException:
                    pass
                self.session = None

    # ---------------------------------------------------------------- data

    def counters(self) -> dict[str, tuple[int, int]]:
        return parse_counters(self.get("/api/network"))

    def devices(self) -> dict[str, RouterDevice]:
        return parse_devices(self.get("/api/devices"))


# verify=False would otherwise warn on every request.
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
