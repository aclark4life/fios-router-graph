import ipaddress
import struct
from datetime import UTC, datetime, timedelta

import pytest

from fios_router_graph.discovery import (
    dns_encode,
    load_oui,
    parse_arp,
    parse_ip_neigh,
    ptr_answers,
    vendor_for,
)
from fios_router_graph.network.collector import ScanResult, record_scan
from fios_router_graph.network.models import Device, DeviceNames, DeviceSample, Scan
from fios_router_graph.router import RouterDevice

NET = ipaddress.ip_network("192.168.1.0/24")
T1 = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
T2 = T1 + timedelta(minutes=5)

TV = "aa:bb:cc:00:00:01"
PHONE = "aa:bb:cc:00:00:02"
GUEST = "aa:bb:cc:00:00:03"
OLD = "aa:bb:cc:00:00:04"


# ---------------------------------------------------------------- parsers


def test_parse_ip_neigh_keeps_confirmed_entries():
    out = """[
      {"dst": "192.168.1.1", "lladdr": "A0:B5:49:00:00:01", "state": ["REACHABLE"]},
      {"dst": "192.168.1.9", "lladdr": "aa:bb:cc:00:00:09", "state": ["STALE"]},
      {"dst": "192.168.1.8", "state": ["FAILED"]}
    ]"""
    assert parse_ip_neigh(out) == {"192.168.1.1": "a0:b5:49:00:00:01"}


def test_parse_arp_on_macos():
    out = (
        "? (192.168.1.1) at a0:b5:49:0:0:1 on en0 ifscope [ethernet]\n"
        "? (192.168.1.7) at (incomplete) on en0 ifscope [ethernet]\n"
        "? (192.168.1.255) at ff:ff:ff:ff:ff:ff on en0 ifscope [ethernet]\n"
        "? (10.0.0.2) at aa:bb:cc:0:0:9 on utun3 ifscope [ethernet]\n"
    )
    assert parse_arp(out, "en0") == {"192.168.1.1": "a0:b5:49:00:00:01"}


def test_vendors(tmp_path):
    oui = tmp_path / "oui.txt"
    oui.write_text("A0-B5-49   (hex)\t\tExample Corp\nA0B549     (base 16)\t\tExample Corp\n")
    vendors = load_oui(str(oui))
    assert vendors == {"a0:b5:49": "Example Corp"}
    assert vendor_for("a0:b5:49:00:00:01", vendors) == "Example Corp"
    assert vendor_for("a2:b5:49:00:00:01", vendors) == "Private address"
    assert load_oui(str(tmp_path / "missing.txt")) == {}


def test_ptr_answers_with_name_compression():
    question = dns_encode("20.1.168.192.in-addr.arpa")
    answer = (
        b"\xc0\x0c"  # the name: a pointer to the question's name at offset 12
        + struct.pack("!HHIH", 12, 1, 120, 0)  # PTR, IN, TTL; length patched below
    )
    target = dns_encode("Living-Room-TV.local")
    answer = answer[:-2] + struct.pack("!H", len(target)) + target
    packet = struct.pack("!HHHHHH", 0, 0x8400, 1, 1, 0, 0) + question + b"\0\x0c\0\x01" + answer
    assert ptr_answers(packet) == {"20.1.168.192.in-addr.arpa": "Living-Room-TV.local"}


# ---------------------------------------------------------------- record_scan


@pytest.fixture
def clean_history():
    for model in (DeviceSample, Scan):
        model.objects.all().delete()
    yield
    for model in (DeviceSample, Scan):
        model.objects.all().delete()


def scan(ts, **kwargs):
    return record_scan(ts, NET, ScanResult(**kwargs), vendors={})


@pytest.mark.django_db
def test_devices_from_arp_and_the_router(clean_history):
    online = scan(
        T1,
        found={"192.168.1.20": TV},
        router={
            TV: RouterDevice(
                mac=TV, online=True, ip="192.168.1.20", name="TV", connection="Ethernet"
            ),
            # A sleeping phone: no ARP answer, but the router reports its signal.
            PHONE: RouterDevice(
                mac=PHONE,
                online=True,
                ip="192.168.1.21",
                connection="Wi-Fi 5 GHz",
                rssi=-60,
                rate="866 Mbps",
                rate_mbps=866.0,
                airtime=0.1,
            ),
            # Guest network: a different subnet ARP can't reach.
            GUEST: RouterDevice(
                mac=GUEST, online=True, ip="192.168.200.5", connection="Guest Wi-Fi"
            ),
            # Listed as connected, but silent on the LAN with no signal: stale.
            OLD: RouterDevice(mac=OLD, online=True, ip="192.168.1.40", connection="Ethernet"),
        },
        mdns={"192.168.1.20": "Living-Room-TV.local"},
        dns={"192.168.1.20": "tv.home"},
    )
    assert online == 3
    assert Scan.objects.get().online == 3

    tv = Device.objects.get(mac=TV)
    assert (tv.ip, tv.name, tv.connection, tv.last_seen) == ("192.168.1.20", "TV", "Ethernet", T1)
    assert (tv.names.mdns, tv.names.dns) == ("Living-Room-TV.local", "tv.home")

    phone = Device.objects.get(mac=PHONE)
    assert (phone.rssi, phone.rate, phone.last_seen) == (-60, "866 Mbps", T1)
    assert Device.objects.get(mac=GUEST).last_seen == T1
    # Only on the router's list: not stored until it's online.
    assert not Device.objects.filter(mac=OLD).exists()

    samples = {s.mac: s for s in DeviceSample.objects.all()}
    assert (samples[PHONE].online, samples[PHONE].airtime, samples[PHONE].rate) == (
        True,
        0.1,
        866.0,
    )
    assert OLD not in samples


@pytest.mark.django_db
def test_names_and_address_survive_a_quiet_scan(clean_history):
    scan(T1, found={"192.168.1.20": TV}, mdns={"192.168.1.20": "Living-Room-TV.local"})
    Device.objects.filter(mac=TV).update(label="Big TV")

    # Next scan: the TV is off; the router remembers it at an old address.
    online = scan(T2, found={}, router={TV: RouterDevice(mac=TV, online=False, ip="192.168.1.99")})
    assert online == 0
    tv = Device.objects.get(mac=TV)
    assert tv.ip == "192.168.1.20"  # an offline device keeps its last address
    assert tv.names.mdns == "Living-Room-TV.local"
    assert tv.label == "Big TV"  # the user's label is never touched
    assert (tv.first_seen, tv.last_seen) == (T1, T1)
    assert [s.online for s in DeviceSample.objects.filter(mac=TV).order_by("ts")] == [True, False]


@pytest.mark.django_db
def test_arp_beats_a_stale_router_entry(clean_history):
    # The router says OLD is at .20, but the TV answers there now.
    scan(
        T1,
        found={"192.168.1.20": TV},
        router={OLD: RouterDevice(mac=OLD, online=True, ip="192.168.1.20", rssi=-50)},
    )
    assert not Device.objects.filter(mac=OLD).exists()


@pytest.mark.django_db
def test_devices_gone_a_day_are_forgotten(clean_history):
    scan(T1, found={"192.168.1.20": TV, "192.168.1.21": PHONE})
    # A document from before devices had to be online to be stored.
    Device.objects.create(mac=OLD, first_seen=T1, last_seen=None)
    remembered = {TV: RouterDevice(mac=TV, online=False, ip="192.168.1.20")}

    # The phone stays; the TV is off, though the router still lists it.
    scan(T1 + timedelta(hours=23), found={"192.168.1.21": PHONE}, router=remembered)
    assert set(Device.objects.values_list("mac", flat=True)) == {TV, PHONE}

    scan(T1 + timedelta(hours=24, minutes=5), found={"192.168.1.21": PHONE}, router=remembered)
    assert list(Device.objects.values_list("mac", flat=True)) == [PHONE]
    assert set(DeviceSample.objects.values_list("mac", flat=True)) == {PHONE}

    # Back online: a new device, with a new history.
    later = T1 + timedelta(days=2)
    scan(later, found={"192.168.1.20": TV})
    assert Device.objects.get(mac=TV).first_seen == later


def test_names_default():
    assert Device(mac=TV, names=DeviceNames()).name == ""
