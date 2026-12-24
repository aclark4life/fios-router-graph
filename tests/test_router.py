"""Tests for the router client, against a fake router.

The JSON here is written by hand from the fields the client reads, not
captured from a real router.
"""

import hashlib
import json

import pytest
import requests
from requests.adapters import BaseAdapter

from fios_router_graph import router as router_module
from fios_router_graph.router import (
    LoginError,
    Router,
    RouterDevice,
    parse_counters,
    parse_devices,
)

PASSWORD = "hunter2"
SALT = "abc123"

NETWORK = [
    {"name": "Broadband Connection (Ethernet/Coax)", "rxBytes": "5000", "txBytes": "700"},
    {"name": "2.4GHz Wireless Access Point", "rxBytes": 30, "txBytes": 400},
    {"name": "5.0GHz Wireless Access Point", "rxBytes": 60, "txBytes": 900},
    {"name": "Ethernet", "rxBytes": 10, "txBytes": 100},
    {"name": "Coax", "rxBytes": 0, "txBytes": 0},
    {"name": "Network (Home/Office)", "rxBytes": 1, "txBytes": 1},
]

DEVICES = [
    {
        "mac": "AA:BB:CC:DD:EE:01",
        "name": "Living-Room-TV",
        "ipAddress": "192.168.1.20",
        "connectionType": 5,
        "frequency": 5,
        "status": True,
        "rssi": -55,
        "modulationRate": 866,
        "sampleAirtimeAllocation": "0.1,0.3,0.2",
    },
    {
        "mac": "aa:bb:cc:dd:ee:02",
        "name": "new-host-3",
        "ipAddress": "192.168.1.21",
        "connectionType": 0,
        "status": True,
        "linkSpeed": 1000,
    },
    {
        "mac": "aa:bb:cc:dd:ee:03",
        "name": "192.168.1.22",
        "connectionType": 6,
        "frequency": 2.4,
        "status": False,
        "rssi": -70,
    },
    {"mac": "not-a-mac", "name": "junk"},
]


# ---------------------------------------------------------------- parsing


def test_parse_counters():
    assert parse_counters(NETWORK) == {
        "wan": (5000, 700),
        # LAN segments are flipped: rx is what the router sent to devices.
        "wifi-2.4": (400, 30),
        "wifi-5": (900, 60),
        "ethernet": (100, 10),
        "coax": (0, 0),
    }


def test_parse_devices():
    devices = parse_devices(DEVICES)
    assert list(devices) == ["aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02", "aa:bb:cc:dd:ee:03"]

    assert devices["aa:bb:cc:dd:ee:01"] == RouterDevice(
        mac="aa:bb:cc:dd:ee:01",
        online=True,
        ip="192.168.1.20",
        name="Living-Room-TV",
        connection="Wi-Fi 5 GHz",
        rate="866 Mbps",
        rssi=-55,
        rate_mbps=866.0,
        airtime=pytest.approx(0.2),
    )
    # Placeholder names are dropped; wired devices get no Wi-Fi details.
    assert devices["aa:bb:cc:dd:ee:02"] == RouterDevice(
        mac="aa:bb:cc:dd:ee:02",
        online=True,
        ip="192.168.1.21",
        connection="Ethernet",
        rate="1000 Mbps",
    )
    # Offline Wi-Fi devices keep their connection but no signal.
    offline = devices["aa:bb:cc:dd:ee:03"]
    assert (offline.name, offline.connection, offline.rssi) == (None, "Guest Wi-Fi 2.4 GHz", None)


# ---------------------------------------------------------------- the client


class FakeRouter(BaseAdapter):
    """Answers requests the way the router's admin API does."""

    def __init__(self, accept_login=True):
        super().__init__()
        self.accept_login = accept_login
        self.requests = []  # (method, path)
        self.sessions = set()  # session cookies currently valid
        self.logins = 0

    def send(self, request, **kwargs):
        path = request.path_url
        self.requests.append((request.method, path))
        cookies = dict(
            c.split("=", 1) for c in (request.headers.get("Cookie") or "").split("; ") if c
        )
        logged_in = cookies.get("session") in self.sessions

        if path == "/api/login" and request.method == "GET":
            if logged_in:
                return self._response(request, 200, {})
            return self._response(request, 401, {"passwordSalt": SALT})

        if path == "/api/login":
            body = json.loads(request.body)
            expected = hashlib.sha512((PASSWORD + SALT).encode()).hexdigest()
            if not self.accept_login or body["password"] != expected:
                return self._response(request, 401, {"error": 3, "denyState": 1})
            self.logins += 1
            session = f"s{self.logins}"
            self.sessions.add(session)
            return self._response(
                request, 200, {}, cookies={"session": session, "XSRF-TOKEN": f"x{session}"}
            )

        if not logged_in or request.headers.get("X-XSRF-TOKEN") != f"x{cookies['session']}":
            return self._response(request, 401, {})
        if path == "/api/logout":
            self.sessions.discard(cookies["session"])
            return self._response(request, 200, None)
        if path == "/api/network":
            return self._response(request, 200, NETWORK)
        if path == "/api/devices":
            return self._response(request, 200, DEVICES)
        return self._response(request, 404, {})

    def _response(self, request, status, body, cookies=None):
        response = requests.Response()
        response.status_code = status
        response.request = request
        response.url = request.url
        response._content = b"" if body is None else json.dumps(body).encode()
        # Picked up by the session hook in make_router().
        response.cookies_to_set = cookies or {}
        return response

    def close(self):
        pass


@pytest.fixture
def fake():
    return FakeRouter()


def make_router(fake):
    def session_factory():
        session = requests.Session()
        session.mount("https://", fake)
        # A BaseAdapter can't set cookies through headers, so copy them over.
        session.hooks["response"].append(
            lambda r, **kw: session.cookies.update(getattr(r, "cookies_to_set", {}))
        )
        return session

    return Router("router.test", PASSWORD, session_factory=session_factory)


def test_logs_in_with_salted_password(fake):
    router = make_router(fake)
    assert router.counters()["wan"] == (5000, 700)
    assert fake.requests == [
        ("GET", "/api/login"),
        ("POST", "/api/login"),
        ("GET", "/api/network"),
    ]


def test_reuses_the_session(fake):
    router = make_router(fake)
    router.counters()
    router.devices()
    assert fake.logins == 1


def test_logs_in_again_when_the_session_expires(fake):
    router = make_router(fake)
    router.counters()
    fake.sessions.clear()  # the router dropped the idle session
    assert "aa:bb:cc:dd:ee:01" in router.devices()
    assert fake.logins == 2


def test_waits_after_a_failed_login(monkeypatch):
    fake = FakeRouter(accept_login=False)
    router = make_router(fake)
    with pytest.raises(LoginError, match="401"):
        router.counters()
    # A second try doesn't reach the router at all.
    count = len(fake.requests)
    with pytest.raises(LoginError, match="disabled"):
        router.counters()
    assert len(fake.requests) == count

    # Once the wait is over, it tries again.
    monkeypatch.setattr(router_module.time, "monotonic", lambda: router.retry_at + 1)
    with pytest.raises(LoginError, match="401"):
        router.counters()
    assert len(fake.requests) > count


def test_logout_frees_the_session(fake):
    router = make_router(fake)
    router.counters()
    router.logout()
    assert fake.sessions == set()
    assert fake.requests[-1] == ("GET", "/api/logout")
    router.logout()  # a second logout is harmless
