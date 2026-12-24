import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "fios_router_graph.settings")

application = get_wsgi_application()
