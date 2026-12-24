"""Graph data, computed by MongoDB aggregation pipelines over the history.

Each graph point is a time bucket: 5 minutes for the day graph, 30 minutes
for the week, 2 hours for the month and a day for the year, as MRTG draws
them. A pipeline $match-es the range, then $group-s samples into buckets
with $dateTrunc and totals or averages them. MongoDB does the work next to
the data and returns one document per bucket.

Results use Unix seconds for times, as the page's JavaScript expects.
"""

from __future__ import annotations

import socket
from datetime import UTC, datetime, timedelta

from django.db import connection
from django.utils import timezone

from .models import Device, DeviceSample, Scan, TrafficSample

# range -> (span, bucket), in seconds
RANGES = {
    "day": (86400, 300),
    "week": (7 * 86400, 1800),
    "month": (31 * 86400, 7200),
    "year": (366 * 86400, 86400),
}
LIVE_SECONDS = 90
# Router segments, in the order the page lists them; other interfaces are the host's.
SEGMENTS = ["wan", "wifi-2.4", "wifi-5", "ethernet", "coax"]


def collection(model):
    """The PyMongo collection behind a model, for running pipelines directly.

    With DEBUG on, get_database() returns a query-logging wrapper that passes
    attribute lookups through but not [] indexing, so use get_collection().
    """
    return connection.get_database().get_collection(model._meta.db_table)


def epoch(dt: datetime) -> int:
    return int(dt.timestamp())


def window(range_name: str, now: datetime) -> tuple[int, datetime, datetime]:
    """Return (bucket seconds, start, end) for a range, with start on a bucket boundary."""
    span, bucket = RANGES.get(range_name, RANGES["day"])
    start = (epoch(now) - span) // bucket * bucket
    return bucket, datetime.fromtimestamp(start, UTC), now


def bucket_start(row: dict) -> int:
    """A pipeline row's bucket, in Unix seconds (PyMongo returns naive UTC datetimes)."""
    return epoch(row["_id"].replace(tzinfo=UTC))


def graph(bucket: int, start: datetime, end: datetime, points: list, **extra) -> dict:
    return {"bucket": bucket, "start": epoch(start), "end": epoch(end), "points": points, **extra}


def bucket_of(field: str, bucket: int) -> dict:
    """An expression for the start of the bucket a date falls in.

    $dateTrunc with binSize counts bins from 2000-01-01T00:00Z, a multiple of
    every bucket size here, so buckets line up with whole Unix-time multiples.
    """
    return {"$dateTrunc": {"date": f"${field}", "unit": "minute", "binSize": bucket // 60}}


# ---------------------------------------------------------------- traffic


def rate(total_bytes: int, seconds: float) -> float | None:
    return total_bytes * 8 / seconds if seconds else None


def traffic(iface: str, range_name: str, now: datetime | None = None) -> dict:
    """Average bit/s per bucket for one interface."""
    bucket, start, end = window(range_name, now or timezone.now())
    rows = collection(TrafficSample).aggregate(
        [
            {"$match": {"iface": iface, "ts": {"$gte": start}}},
            {
                "$group": {
                    "_id": bucket_of("ts", bucket),
                    "rx": {"$sum": "$rx"},
                    "tx": {"$sum": "$tx"},
                    "seconds": {"$sum": "$seconds"},
                }
            },
            {"$sort": {"_id": 1}},
        ]
    )
    points = [
        [bucket_start(r), rate(r["rx"], r["seconds"]), rate(r["tx"], r["seconds"])] for r in rows
    ]
    return graph(bucket, start, end, points, iface=iface, range=range_name)


def totals_since(since: datetime) -> dict[str, dict]:
    """{iface: {"rx", "tx", "seconds"}} for every interface since a time."""
    rows = collection(TrafficSample).aggregate(
        [
            {"$match": {"ts": {"$gte": since}}},
            {
                "$group": {
                    "_id": "$iface",
                    "rx": {"$sum": "$rx"},
                    "tx": {"$sum": "$tx"},
                    "seconds": {"$sum": "$seconds"},
                }
            },
        ]
    )
    return {r["_id"]: r for r in rows}


def summary(now: datetime | None = None) -> dict:
    now = now or timezone.now()
    live = {
        iface: {"rx_bps": rate(t["rx"], t["seconds"]), "tx_bps": rate(t["tx"], t["seconds"])}
        for iface, t in totals_since(now - timedelta(seconds=LIVE_SECONDS)).items()
    }
    midnight = timezone.localtime(now).replace(hour=0, minute=0, second=0, microsecond=0)
    today = {iface: {"rx": t["rx"], "tx": t["tx"]} for iface, t in totals_since(midnight).items()}

    ifaces = collection(TrafficSample).distinct("iface")
    ifaces.sort(key=lambda i: (SEGMENTS.index(i) if i in SEGMENTS else len(SEGMENTS), i))

    # The collector runs in another process, so tell where its counters come
    # from by what it recorded lately: LAN segments only come from the router.
    if any(i in live for i in SEGMENTS[1:]):
        source = "router"
    elif "wan" in live:
        source = "upnp"
    else:
        source = None

    last = Scan.objects.order_by("-ts").first()
    return {
        "host": socket.gethostname(),
        "now": epoch(now),
        "live": live,
        "today": today,
        "ifaces": ifaces,
        "source": source,
        "online": last.online if last else None,
        "last_scan": epoch(last.ts) if last else None,
    }


# ---------------------------------------------------------------- devices


def devices() -> dict:
    last = Scan.objects.order_by("-ts").first()
    out = []
    for d in Device.objects.all():
        names = d.names
        out.append(
            {
                "mac": d.mac,
                "ip": d.ip,
                "vendor": d.vendor or None,
                "label": d.label or None,
                "router": (names and names.router) or None,
                "mdns": (names and names.mdns) or None,
                "upnp": (names and names.upnp) or None,
                "dns": (names and names.dns) or None,
                "conn": d.connection or None,
                "rssi": d.rssi,
                "rate": d.rate or None,
                "first_seen": epoch(d.first_seen),
                "last_seen": epoch(d.last_seen) if d.last_seen else None,
                # Online means seen by the latest scan.
                "online": bool(last and d.last_seen and d.last_seen >= last.ts),
            }
        )
    return {"last_scan": epoch(last.ts) if last else None, "devices": out}


def device_history(mac: str, range_name: str, now: datetime | None = None) -> dict:
    """Per bucket: % of scans online, then average airtime %, signal and link rate."""
    bucket, start, end = window(range_name, now or timezone.now())
    rows = collection(DeviceSample).aggregate(
        [
            {"$match": {"mac": mac.lower(), "ts": {"$gte": start}}},
            {
                "$group": {
                    "_id": bucket_of("ts", bucket),
                    # $avg skips non-numbers, booleans included, so count
                    # online scans as 1 and offline ones as 0.
                    "online": {"$avg": {"$cond": ["$online", 100, 0]}},
                    # Averages of fields that are null when offline or wired:
                    # they stay null when the whole bucket has none.
                    "airtime": {"$avg": "$airtime"},
                    "rssi": {"$avg": "$rssi"},
                    "rate": {"$avg": "$rate"},
                }
            },
            {"$sort": {"_id": 1}},
        ]
    )
    points = [[bucket_start(r), r["online"], r["airtime"], r["rssi"], r["rate"]] for r in rows]
    return graph(bucket, start, end, points, mac=mac)


def scans(range_name: str, now: datetime | None = None) -> dict:
    """The most devices online at once, per bucket."""
    bucket, start, end = window(range_name, now or timezone.now())
    rows = collection(Scan).aggregate(
        [
            {"$match": {"ts": {"$gte": start}}},
            {"$group": {"_id": bucket_of("ts", bucket), "online": {"$max": "$online"}}},
            {"$sort": {"_id": 1}},
        ]
    )
    points = [[bucket_start(r), r["online"]] for r in rows]
    return graph(bucket, start, end, points)
