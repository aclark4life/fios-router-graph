"""The page and the JSON API its JavaScript reads.

The page uses relative URLs (api/...), so the app works under any prefix,
like /network/ behind a proxy.
"""

import json
import re
import socket

from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods

from . import stats
from .models import Device, Scan, forget

MAC = re.compile(r"[0-9a-f]{2}(:[0-9a-f]{2}){5}")


@ensure_csrf_cookie  # the page's JavaScript sends it back when changing a device
@require_GET
def index(request):
    return render(request, "network/index.html", {"host": socket.gethostname()})


@never_cache
@require_GET
def summary(request):
    return JsonResponse(stats.summary())


@never_cache
@require_GET
def traffic(request):
    iface = request.GET.get("iface", "wan")
    return JsonResponse(stats.traffic(iface, request.GET.get("range", "day")))


@never_cache
@require_GET
def devices(request):
    return JsonResponse(stats.devices())


@never_cache
@require_GET
def device(request):
    mac = request.GET.get("mac", "").lower()
    if not MAC.fullmatch(mac):
        return JsonResponse({"error": "expected ?mac=aa:bb:cc:dd:ee:ff"}, status=400)
    return JsonResponse(stats.device_history(mac, request.GET.get("range", "day")))


@never_cache
@require_GET
def scans(request):
    return JsonResponse(stats.scans(request.GET.get("range", "day")))


@require_http_methods(["POST", "DELETE"])
def change_device(request, mac):
    """POST {"label": "..."} to name a device (empty to clear); DELETE to forget it."""
    mac = mac.lower()
    if request.method == "DELETE":
        device = Device.objects.filter(mac=mac).first()
        if device is None:
            return JsonResponse({"error": "no such device"}, status=404)
        last = Scan.objects.order_by("-ts").first()
        if last and device.last_seen and device.last_seen >= last.ts:
            # The next scan would only find it again.
            return JsonResponse({"error": "device is online"}, status=409)
        forget([mac])
        return JsonResponse({"ok": True})
    try:
        text = str(json.loads(request.body)["label"]).strip()[:64]
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"error": 'expected {"label": ...}'}, status=400)
    updated = Device.objects.filter(mac=mac).update(label=text)
    if not updated:
        return JsonResponse({"error": "no such device"}, status=404)
    return JsonResponse({"ok": True})
