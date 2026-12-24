from django.contrib import admin

from .models import Device, DeviceSample, Scan, TrafficSample


@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = ["mac", "name", "ip", "vendor", "connection", "last_seen"]
    search_fields = ["mac", "ip", "vendor", "label"]


class HistoryAdmin(admin.ModelAdmin):
    """Read-only: history is written by the collector, not edited by hand."""

    ordering = ["-ts"]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(TrafficSample)
class TrafficSampleAdmin(HistoryAdmin):
    list_display = ["ts", "iface", "rx", "tx"]
    list_filter = ["iface"]


@admin.register(DeviceSample)
class DeviceSampleAdmin(HistoryAdmin):
    list_display = ["ts", "mac", "online", "airtime", "rssi", "rate"]


@admin.register(Scan)
class ScanAdmin(HistoryAdmin):
    list_display = ["ts", "online"]
