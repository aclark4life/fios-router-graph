from datetime import UTC, datetime

import pytest

from fios_router_graph.discovery import normalize_mac, parse_soap
from fios_router_graph.network.collector import Sampler, TrafficRecorder
from fios_router_graph.network.models import TrafficSample

TS = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def deltas(recorder, readings, **kwargs):
    """Feed (time, rx, tx) readings; return (rx, tx) per sample, None for no sample."""
    out = []
    for now, rx, tx in readings:
        sample = recorder.record("wan", now, rx, tx, ts=TS, max_gap=90, **kwargs)
        out.append(sample and (sample.rx, sample.tx))
    return out


def test_first_reading_is_only_a_baseline():
    assert deltas(TrafficRecorder(), [(0, 1000, 100), (30, 1500, 300)]) == [None, (500, 200)]


def test_gap_starts_over():
    assert deltas(TrafficRecorder(), [(0, 0, 0), (30, 10, 10), (200, 50, 50), (230, 60, 60)]) == [
        None,
        (10, 10),
        None,  # 170 s since the last reading: don't lump it into one sample
        (10, 10),
    ]


def test_reset_counter_is_skipped():
    assert deltas(TrafficRecorder(), [(0, 5000, 5000), (30, 10, 10), (60, 30, 40)]) == [
        None,
        None,
        (20, 30),
    ]


def test_32_bit_wrap():
    wrap = 2**32
    readings = [(0, wrap - 100, 0), (10, 50, 10)]
    assert deltas(TrafficRecorder(), readings, wrap=wrap) == [None, (150, 10)]


def test_reboot_is_not_mistaken_for_a_wrap():
    # Dropping from 1 GB to 50 would be a wrap through 3.3 GB in 10 s
    # (2.6 Gbit/s), faster than the link: the router rebooted.
    readings = [(0, 1_000_000_000, 0), (10, 50, 10)]
    assert deltas(TrafficRecorder(), readings, wrap=2**32) == [None, None]


def test_fast_wrap_near_the_top_is_kept():
    # From 4.0 GB to 50 is a wrap through 295 MB in 10 s (236 Mbit/s): believable.
    readings = [(0, 4_000_000_000, 0), (10, 50, 10)]
    assert deltas(TrafficRecorder(), readings, wrap=2**32) == [None, (294_967_346, 10)]


def test_sources_are_counted_separately():
    recorder = TrafficRecorder()
    recorder.record("wan", 0, 1000, 0, max_gap=90, source="router")
    # A first UPnP reading of a different counter isn't compared with the router's.
    assert recorder.record("wan", 10, 50, 0, max_gap=90, source="upnp") is None


def test_normalize_mac():
    assert normalize_mac("A0:B5:9:0:1C:FF") == "a0:b5:09:00:1c:ff"


def test_parse_soap():
    body = b"""<?xml version="1.0"?>
    <s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>
    <u:GetTotalBytesReceivedResponse xmlns:u="urn:x">
    <NewTotalBytesReceived>123456</NewTotalBytesReceived>
    </u:GetTotalBytesReceivedResponse></s:Body></s:Envelope>"""
    assert parse_soap(body) == {"NewTotalBytesReceived": "123456"}


# ---------------------------------------------------------------- Sampler


class FakeRouter:
    def __init__(self):
        self.rx = 0
        self.fail = False

    def counters(self):
        if self.fail:
            raise OSError("router unreachable")
        self.rx += 1000
        return {"wan": (self.rx, 10), "wifi-5": (self.rx // 2, 5)}


class FakeUpnp:
    def __init__(self):
        self.rx = 0

    def counters(self):
        self.rx += 300
        return self.rx, 3


@pytest.fixture
def clean_traffic():
    TrafficSample.objects.all().delete()
    yield
    TrafficSample.objects.all().delete()


@pytest.mark.django_db
def test_sampler_prefers_the_router_and_falls_back_to_upnp(clean_traffic):
    router, upnp = FakeRouter(), FakeUpnp()
    host = iter([(0, 0), (100, 50), (200, 100), (300, 150), (400, 200)])
    sampler = Sampler("en0", router, upnp, lambda iface: next(host))

    assert sampler.sample() == []  # first readings are baselines
    samples = sampler.sample()
    assert (sampler.source, sampler.interval) == ("router", 30)
    assert {(s.iface, s.rx, s.tx) for s in samples} == {
        ("wan", 1000, 0),
        ("wifi-5", 500, 0),
        ("en0", 100, 50),
    }
    assert TrafficSample.objects.count() == 3

    router.fail = True
    assert {s.iface for s in sampler.sample()} == {"en0"}  # UPnP's first reading
    assert (sampler.source, sampler.interval) == ("upnp", 10)
    assert {(s.iface, s.rx) for s in sampler.sample()} == {("wan", 300), ("en0", 100)}
