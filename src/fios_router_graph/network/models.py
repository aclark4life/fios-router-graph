"""What fios-router-graph stores in MongoDB.

Device is an ordinary collection: one document per MAC address, updated in
place as the collector learns more about it.

TrafficSample, DeviceSample and Scan are history. They live in MongoDB
time-series collections, which store samples in time buckets and delete them
after 400 days on their own. django-mongodb-backend can't create time-series
collections, so these models are `managed = False` and migration 0002
creates their collections with PyMongo. The ORM reads and inserts them like
any other model.
"""

from django.db import models
from django_mongodb_backend.fields import EmbeddedModelField
from django_mongodb_backend.models import EmbeddedModel


class DeviceNames(EmbeddedModel):
    """Each name a device was seen under, by where it came from."""

    router = models.CharField(max_length=255, blank=True)
    mdns = models.CharField(max_length=255, blank=True)
    upnp = models.CharField(max_length=255, blank=True)
    dns = models.CharField(max_length=255, blank=True)


class Device(models.Model):
    mac = models.CharField(max_length=17, unique=True)
    ip = models.GenericIPAddressField(null=True, blank=True)
    vendor = models.CharField(max_length=255, blank=True)
    # A name the user chose; overrides everything in `names`.
    label = models.CharField(max_length=255, blank=True)
    names = EmbeddedModelField(DeviceNames, null=True, blank=True)
    # How it's connected, from the router: "Wi-Fi 5 GHz", "Ethernet 2", ...
    connection = models.CharField(max_length=64, blank=True)
    rssi = models.IntegerField(null=True, blank=True)  # Wi-Fi signal, dBm
    rate = models.CharField(max_length=32, blank=True)  # Wi-Fi link rate, as shown
    first_seen = models.DateTimeField()
    # Empty only in documents from before devices had to be online to be stored.
    last_seen = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["mac"]

    def __str__(self):
        return self.name or self.mac

    @property
    def name(self):
        """The best name we have: the user's label, then the router's, mDNS, UPnP, DNS."""
        if self.label:
            return self.label
        names = self.names
        if names:
            for name in (names.router, names.mdns, names.upnp, names.dns):
                if name:
                    return name
        return ""


def forget(macs: list[str]) -> None:
    """Delete devices and their history. One that comes back online is new."""
    DeviceSample.objects.filter(mac__in=macs).delete()
    Device.objects.filter(mac__in=macs).delete()


class TrafficSample(models.Model):
    """Bytes received and sent on one interface since the previous sample."""

    ts = models.DateTimeField()
    # "wan", "wifi-2.4", "wifi-5", "ethernet", "coax", or one of the host's own interfaces.
    iface = models.CharField(max_length=32)
    rx = models.BigIntegerField()
    tx = models.BigIntegerField()
    # How long the sample covers. Rates are bytes over seconds actually
    # sampled, so a gap in collection doesn't read as an idle link.
    seconds = models.FloatField(default=0)

    class Meta:
        managed = False
        db_table = "network_trafficsample"


class DeviceSample(models.Model):
    """One device's state at one scan."""

    ts = models.DateTimeField()
    mac = models.CharField(max_length=17)
    online = models.BooleanField()
    # Wi-Fi only: share of the radio's airtime (%), signal (dBm), link rate (Mbit/s).
    airtime = models.FloatField(null=True)
    rssi = models.IntegerField(null=True)
    rate = models.FloatField(null=True)

    class Meta:
        managed = False
        db_table = "network_devicesample"


class Scan(models.Model):
    """How many devices were online at one scan."""

    ts = models.DateTimeField()
    online = models.IntegerField()

    class Meta:
        managed = False
        db_table = "network_scan"
