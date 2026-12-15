"""mapso: a MapLibre map widget for large geospatial data.

    from mapso.marimo import Map     # in marimo
    from mapso.jupyter import Map    # in Jupyter
    from mapso.shiny import Map      # in Shiny for Python
    from mapso import Map            # the plain map, no notebook integration
"""

# first, before anything imports maplibre: silences its import-time warning about the
# shiny bindings mapso does not use (see logs.py)
from mapso import logs as _logs  # noqa: F401

__all__ = ["Map"]


def __getattr__(name):
    # lazy, so `import mapso` (and the integration modules) stay cheap
    if name == "Map":
        from mapso.map import Map

        return Map
    raise AttributeError(f"module 'mapso' has no attribute {name!r}")
