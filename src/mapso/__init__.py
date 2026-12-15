"""mapso: a MapLibre map widget for large geospatial data.

    from mapso.marimo import Map     # in marimo
    from mapso.jupyter import Map    # in Jupyter
    from mapso.shiny import Map      # in Shiny for Python
    from mapso import Map            # the plain map, no notebook integration
"""

# logs first, before anything imports maplibre: it silences maplibre's import warning
from importlib.metadata import PackageNotFoundError as _PackageNotFoundError
from importlib.metadata import version as _version

from mapso import logs as _logs  # noqa: F401

try:
    __version__ = _version("mapso")
except _PackageNotFoundError:  # an uninstalled source tree
    __version__ = "0.0.0+unknown"

__all__ = ["Map", "__version__"]


def __getattr__(name):
    # lazy, so `import mapso` stays cheap
    if name == "Map":
        from mapso.map import Map

        return Map
    raise AttributeError(f"module 'mapso' has no attribute {name!r}")
