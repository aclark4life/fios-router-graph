from django.shortcuts import render

from fios_router_graph import __version__


def index(request):
    return render(request, "network/index.html", {"version": __version__})
