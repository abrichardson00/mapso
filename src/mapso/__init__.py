"""mapso: a MapLibre map widget for large geospatial data. See mapso.map.Map."""

# first, before anything imports maplibre: silences its import-time warning about the
# shiny bindings mapso does not use (see logs.py)
from mapso import logs as _logs  # noqa: F401
