from datetime import UTC, datetime, timedelta

import pytest
from django.db import connection

from fios_router_graph.network.models import (
    Device,
    DeviceNames,
    DeviceSample,
    Scan,
    TrafficSample,
)

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


@pytest.fixture
def history():
    """Empty the time-series collections around a test.

    The backend has no transactions, so Django empties the test database
    after each test instead of rolling back, and that skips unmanaged models.
    """
    models = (TrafficSample, DeviceSample, Scan)
    for model in models:
        model.objects.all().delete()
    yield
    for model in models:
        model.objects.all().delete()


@pytest.mark.django_db
def test_history_collections_are_time_series():
    db = connection.get_database()
    info = {c["name"]: c for c in db.list_collections()}
    for name, meta in [
        ("network_trafficsample", "iface"),
        ("network_devicesample", "mac"),
        ("network_scan", None),
    ]:
        options = info[name]["options"]
        assert info[name]["type"] == "timeseries"
        assert options["timeseries"]["timeField"] == "ts"
        assert options["timeseries"].get("metaField") == meta
        assert options["expireAfterSeconds"] == 400 * 86400


@pytest.mark.django_db
def test_traffic_samples_round_trip(history):
    TrafficSample.objects.bulk_create(
        [
            TrafficSample(ts=NOW, iface="wan", rx=1000, tx=200),
            TrafficSample(ts=NOW + timedelta(seconds=30), iface="wan", rx=3000, tx=400),
            TrafficSample(ts=NOW, iface="wifi", rx=50, tx=5),
        ]
    )
    wan = TrafficSample.objects.filter(iface="wan").order_by("ts")
    assert [(s.rx, s.tx) for s in wan] == [(1000, 200), (3000, 400)]
    assert wan[0].ts == NOW


@pytest.mark.django_db
def test_device_samples_and_scans(history):
    DeviceSample.objects.create(
        ts=NOW, mac="aa:bb:cc:dd:ee:ff", online=True, airtime=0.25, rssi=-55, rate=866.7
    )
    DeviceSample.objects.create(ts=NOW, mac="11:22:33:44:55:66", online=False)
    Scan.objects.create(ts=NOW, online=1)

    sample = DeviceSample.objects.get(mac="aa:bb:cc:dd:ee:ff")
    assert (sample.online, sample.airtime, sample.rssi, sample.rate) == (True, 0.25, -55, 866.7)
    assert DeviceSample.objects.get(mac="11:22:33:44:55:66").rssi is None
    assert Scan.objects.get().online == 1


@pytest.mark.django_db
def test_device_names_are_embedded():
    Device.objects.create(
        mac="aa:bb:cc:dd:ee:ff",
        ip="192.168.1.20",
        names=DeviceNames(mdns="Living-Room-TV.local", dns="tv.home"),
        first_seen=NOW,
        last_seen=NOW,
    )
    raw = connection.get_database()["network_device"].find_one({"mac": "aa:bb:cc:dd:ee:ff"})
    # One document, with the names nested inside it.
    assert raw["names"]["mdns"] == "Living-Room-TV.local"

    device = Device.objects.get(names__mdns="Living-Room-TV.local")
    assert device.names.dns == "tv.home"


def test_device_name_preference():
    device = Device(mac="aa:bb:cc:dd:ee:ff")
    assert device.name == ""
    assert str(device) == "aa:bb:cc:dd:ee:ff"

    device.names = DeviceNames(dns="tv.home", mdns="Living-Room-TV.local")
    assert device.name == "Living-Room-TV.local"

    device.names.router = "TV"
    assert device.name == "TV"

    device.label = "Big TV"
    assert device.name == "Big TV"
