from fios_router_graph import __version__


def test_version_matches_package_metadata() -> None:
    from importlib.metadata import version

    assert __version__ == version("fios-router-graph")
