"""
Shared test helpers, importable as `testutil` from any test folder (tests/ is on the
pytest pythonpath).

The source-variation registry below is the single source of truth for the test matrix:
add a new source by giving it a `storage=` value and listing it here. Universal
invariants apply to everything in VARIATIONS; the capability lists gate the stronger
invariants to the sources that actually promise them.
"""
import json

from map_package import synthetic
from map_package.map import Map
from map_package.map.helpers import GLOBAL_MAP_BOUNDS_WKT as GLOBAL_WKT
from map_package.map.simplification import DensityPolicy

# Aggregation tests pin the bin size so they exercise real aggregation regardless of the
# global TARGET_BIN_PX default (which is a tuning knob the app author may change freely -
# doing so must NOT break the test suite). Pass this via build_source(..., simplification=).
AGG_POLICY = DensityPolicy(target_bin_px=24)

# --- real-data view constants (Europe = ports, SE Asia = fields) --------------------
EUROPE_VIEW = {"zoom": 5, "bounds": {"_sw": {"lng": -30, "lat": 30}, "_ne": {"lng": 40, "lat": 70}}}
EUROPE_POLY = {"type": "Polygon", "coordinates": [[[-10, 40], [-10, 60], [20, 60], [20, 40], [-10, 40]]]}
EUROPE_WKT = "POLYGON((-30 30, -30 70, 40 70, 40 30, -30 30))"
SEA_WKT = "POLYGON((100 -5, 100 15, 125 15, 125 -5, 100 -5))"
SEA_POLY = {"type": "Polygon", "coordinates": [[[105, 0], [105, 10], [120, 10], [120, 0], [105, 0]]]}

# --- synthetic datasets spanning the hard cases (small + fast) ----------------------
DATASETS = {
    "grid_points": synthetic.grid_points(nx=15, ny=15),
    "clustered_points": synthetic.clustered_points(n=500),
    "grid_polygons": synthetic.grid_polygons(nx=10, ny=10),
    "lines": synthetic.lines(n=150),
}

# --- source-variation registry (THE test matrix) -----------------------------------
# There is now a single unified ParquetSource behind every `storage=` value; the registry
# is kept (rather than inlined) so extra variations can be re-added and swept generically.
VARIATIONS = ["parquet", "geoparquet"]              # universal invariants apply to all
CONSERVES_FEATURES = ["parquet", "geoparquet"]      # promises: no features vanish across zoom
EXACT_AGGREGATED_FILTER = ["parquet", "geoparquet"]  # promises: filtering an aggregated view is exact


def build_source(storage: str, df, name: str = "d", **kwargs):
    """Build a Map with one source of the given storage variation. Returns (map, source)."""
    m = Map()
    m.add_data(name, df, storage=storage, **kwargs)
    return m, m.sources[name]


def render(src, zoom, bounds: str = GLOBAL_WKT, filter_sql: str = ""):
    """Render via the public get_data path; assert every geometry is valid GeoJSON."""
    data = src.get_data(zoom, bounds, filter_sql).pl()
    for g in data["geometry"].to_list():
        assert g is not None and "type" in json.loads(g)
    return data
