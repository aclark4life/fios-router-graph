from django.urls import path, re_path

from . import views

app_name = "network"

urlpatterns = [
    path("", views.index, name="index"),
    path("api/summary", views.summary, name="summary"),
    path("api/traffic", views.traffic, name="traffic"),
    path("api/devices", views.devices, name="devices"),
    re_path(r"^api/devices/(?P<mac>[0-9a-fA-F:]{17})$", views.change_device, name="device-change"),
    path("api/device", views.device, name="device"),
    path("api/scans", views.scans, name="scans"),
]
