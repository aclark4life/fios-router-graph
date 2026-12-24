from django.apps import AppConfig


class NetworkConfig(AppConfig):
    default_auto_field = "django_mongodb_backend.fields.ObjectIdAutoField"
    name = "fios_router_graph.network"
    label = "network"
