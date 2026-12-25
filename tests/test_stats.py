import json
from datetime import UTC, datetime, timedelta

import pytest

from fios_router_graph.network import stats
from fios_router_graph.network.models import (
    Device,
    DeviceNames,
    DeviceSample,
    Scan,
    TrafficSample,
)

# 12:07 UTC: inside the 12:05-12:10 five-minute bucket.
NOW = datetime(2026, 12, 23, 12, 7, tzinfo=UTC)
B1205 = int(datetime(2026, 12, 23, 12, 5, tzinfo=UTC).timestamp())
B1200 = B1205 - 300


@pytest.fixture
def history():
    models = (TrafficSample, DeviceSample, Scan)
    for model in models:
        model.objects.all().delete()
    yield
    for model in models:
        model.objects.all().delete()


def traffic(minutes_ago, iface, rx, tx, seconds=30):
    return TrafficSample(
        ts=NOW - timedelta(minutes=minutes_ago), iface=iface, rx=rx, tx=tx, seconds=seconds
    )


@pytest.mark.django_db
def test_traffic_buckets_average_over_sampled_seconds(history):
    TrafficSample.objects.bulk_create(
        [
            # 12:03 and 12:04 fall in the 12:00 bucket: 3000 B in 60 s = 400 bit/s.
            traffic(4, "wan", 1000, 100),
            traffic(3, "wan", 2000, 200),
            # 12:06 in the 12:05 bucket: one 30 s sample, 7500 B = 2000 bit/s.
            # The rest of that bucket wasn't sampled, which doesn't dilute it.
            traffic(1, "wan", 7500, 750),
            traffic(1, "wifi-5", 999, 999),  # another interface: not counted
            traffic(60 * 25, "wan", 1, 1),  # 25 hours ago: outside the day graph
        ]
    )
    data = stats.traffic("wan", "day", now=NOW)
    assert data["bucket"] == 300
    assert data["points"] == [[B1200, 400.0, 40.0], [B1205, 2000.0, 200.0]]
    assert data["end"] == int(NOW.timestamp())


@pytest.mark.django_db
def test_week_buckets_are_half_hours(history):
    TrafficSample.objects.bulk_create([traffic(4, "wan", 1000, 0), traffic(1, "wan", 2000, 0)])
    points = stats.traffic("wan", "week", now=NOW)["points"]
    # Both samples land in the 12:00-12:30 bucket.
    assert points == [[B1200, 3000 * 8 / 60, 0.0]]


@pytest.mark.django_db
def test_summary(history):
    TrafficSample.objects.bulk_create(
        [
            traffic(0.5, "wan", 3750, 375),  # within the last 90 s
            traffic(0.5, "wifi-5", 100, 10),
            traffic(0.5, "en0", 50, 5),
            traffic(30, "wan", 1_000_000, 0),  # earlier today: in "today", not "live"
        ]
    )
    Scan.objects.create(ts=NOW - timedelta(minutes=2), online=7)
    s = stats.summary(now=NOW)
    assert s["live"]["wan"] == {"rx_bps": 1000.0, "tx_bps": 100.0}
    assert s["today"]["wan"] == {"rx": 1_003_750, "tx": 375}
    assert s["ifaces"] == ["wan", "wifi-5", "en0"]  # router segments first
    assert s["source"] == "router"  # LAN segments only come from the router API
    assert (s["online"], s["last_scan"]) == (7, int((NOW - timedelta(minutes=2)).timestamp()))


@pytest.mark.django_db
def test_summary_source_from_upnp_and_nothing(history):
    assert stats.summary(now=NOW)["source"] is None
    TrafficSample.objects.bulk_create([traffic(0.5, "wan", 1, 1)])
    assert stats.summary(now=NOW)["source"] == "upnp"


@pytest.mark.django_db
def test_device_history(history):
    mac = "aa:bb:cc:00:00:01"
    for minutes, online, rssi in [(4, True, -50), (3, False, None), (1, True, -60)]:
        DeviceSample.objects.create(
            ts=NOW - timedelta(minutes=minutes), mac=mac, online=online, rssi=rssi
        )
    points = stats.device_history(mac, "day", now=NOW)["points"]
    assert points == [
        # Online in 1 of 2 scans; the offline scan's null signal isn't averaged in.
        [B1200, 50.0, None, -50.0, None],
        [B1205, 100.0, None, -60.0, None],
    ]


@pytest.mark.django_db
def test_scans_keep_the_peak(history):
    for minutes, online in [(4, 5), (3, 9), (1, 6)]:
        Scan.objects.create(ts=NOW - timedelta(minutes=minutes), online=online)
    assert stats.scans("day", now=NOW)["points"] == [[B1200, 9], [B1205, 6]]


@pytest.mark.django_db
def test_devices_are_online_if_seen_by_the_latest_scan(history):
    scan_at = NOW - timedelta(minutes=2)
    Scan.objects.create(ts=scan_at, online=1)
    Device.objects.create(
        mac="aa:bb:cc:00:00:01",
        label="Big TV",
        names=DeviceNames(mdns="tv.local"),
        first_seen=scan_at,
        last_seen=scan_at,
    )
    Device.objects.create(mac="aa:bb:cc:00:00:02", first_seen=scan_at, last_seen=None)
    data = stats.devices()
    by_mac = {d["mac"]: d for d in data["devices"]}
    assert by_mac["aa:bb:cc:00:00:01"]["online"] is True
    assert (by_mac["aa:bb:cc:00:00:01"]["label"], by_mac["aa:bb:cc:00:00:01"]["mdns"]) == (
        "Big TV",
        "tv.local",
    )
    assert by_mac["aa:bb:cc:00:00:02"]["online"] is False
    assert by_mac["aa:bb:cc:00:00:02"]["router"] is None


# ---------------------------------------------------------------- views


@pytest.mark.django_db
def test_page_and_api(client, history):
    page = client.get("/")
    assert page.status_code == 200
    assert b'<h1><a href="./">Fios Router Graph</a></h1>' in page.content
    assert b'rel="icon"' in page.content
    assert "csrftoken" in page.cookies

    for url in ["/api/summary", "/api/traffic?iface=wan&range=week", "/api/devices", "/api/scans"]:
        response = client.get(url)
        assert response.status_code == 200, url
        assert "no-cache" in response["Cache-Control"]
    assert client.get("/api/device?mac=nope").status_code == 400


@pytest.mark.django_db
def test_rename_needs_csrf_and_a_device(history):
    from django.test import Client

    client = Client(enforce_csrf_checks=True)
    mac = "aa:bb:cc:00:00:01"
    Device.objects.create(mac=mac, first_seen=NOW, last_seen=NOW)
    body = json.dumps({"label": "  Big TV  "})

    assert (
        client.post(f"/api/devices/{mac}", body, content_type="application/json").status_code == 403
    )

    client.get("/")  # sets the CSRF cookie, as the page does
    token = client.cookies["csrftoken"].value
    post = lambda m, b: client.post(  # noqa: E731
        f"/api/devices/{m}", b, content_type="application/json", headers={"X-CSRFToken": token}
    )
    assert post(mac, body).status_code == 200
    assert Device.objects.get(mac=mac).label == "Big TV"
    assert post("aa:bb:cc:00:00:99", body).status_code == 404
    assert post(mac, "not json").status_code == 400


@pytest.mark.django_db
def test_forget_needs_csrf_and_a_device(history):
    from django.test import Client

    client = Client(enforce_csrf_checks=True)
    up, down = "aa:bb:cc:00:00:01", "aa:bb:cc:00:00:02"
    Scan.objects.create(ts=NOW, online=1)
    Device.objects.create(mac=up, first_seen=NOW, last_seen=NOW)
    Device.objects.create(mac=down, first_seen=NOW, last_seen=NOW - timedelta(hours=1))
    DeviceSample.objects.create(ts=NOW, mac=down, online=False)

    assert client.delete(f"/api/devices/{down}").status_code == 403
    client.get("/")
    delete = lambda m: client.delete(  # noqa: E731
        f"/api/devices/{m}", headers={"X-CSRFToken": client.cookies["csrftoken"].value}
    )
    assert delete(down).status_code == 200
    assert list(Device.objects.values_list("mac", flat=True)) == [up]
    assert not DeviceSample.objects.filter(mac=down).exists()
    assert delete(up).status_code == 200  # online too: the next scan adds it back as new
    assert not Device.objects.exists()
    assert delete(down).status_code == 404


@pytest.mark.django_db
def test_api_with_debug_on(client, settings, history):
    # DEBUG makes the backend wrap the database to log queries (as under
    # `runserver`), which once broke every pipeline.
    settings.DEBUG = True
    TrafficSample.objects.bulk_create([traffic(0.5, "wan", 1, 1)])
    for url in ["/api/summary", "/api/traffic", "/api/scans", "/api/device?mac=aa:bb:cc:00:00:01"]:
        assert client.get(url).status_code == 200, url
