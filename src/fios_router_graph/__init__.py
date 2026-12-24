"""fios-router-graph: traffic graphs and a device list for a Verizon Fios router."""

from importlib.metadata import PackageNotFoundError, version

try:
    # Single source of truth: the version in pyproject.toml, as installed.
    __version__ = version("fios-router-graph")
except PackageNotFoundError:  # running from a source tree that isn't installed
    __version__ = "0.0.0"
