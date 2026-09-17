"""
Shared test helpers, importable as `testutil` from any test folder (tests/ is on the
pytest pythonpath).

The source-variation registry below is the single source of truth for the test matrix:
add a new source by giving it a `storage=` value and listing it here. Universal
invariants apply to everything in VARIATIONS; the capability lists gate the stronger
invariants to the sources that actually promise them.
"""
import json

from mapso import synthetic
from mapso.config import TARGET_SIMPLIFY_PX, TILE_PX, WORLD_LON_DEGREES
from mapso.map import Map
from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT as GLOBAL_WKT
from mapso.simplification import DensityPolicy, SimplificationPolicy, ZoomPlan

# Aggregation tests pin the bin size so they exercise real aggregation regardless of the
# global TARGET_BIN_PX default (which is a tuning knob the app author may change freely -
# doing so must NOT break the test suite). Pass this via build_source(..., simplification=).
AGG_POLICY = DensityPolicy(target_bin_px=24)


class FixedPlanPolicy(SimplificationPolicy):
    """A density-independent pyramid (fixed min/max zoom, pinned bin sizes) so render-cache
    tests get a known tile set regardless of the synthetic data's density."""

    def __init__(self, min_zoom: int = 0, max_zoom: int = 8, target_bin_px: float = 24,
                 target_bin_px_nonpoint: float | None = None, max_features_per_bin: int | None = None):
        self.min_zoom, self.max_zoom, self.bin_px = min_zoom, max_zoom, target_bin_px
        self.bin_px_nonpoint = (target_bin_px if target_bin_px_nonpoint is None
                                else target_bin_px_nonpoint)
        self.max_features_per_bin = max_features_per_bin

    def plan(self, stats) -> ZoomPlan:
        return ZoomPlan(
            self.min_zoom, self.max_zoom,
            lambda z, family="POINT": WORLD_LON_DEGREES / (2 ** z) * (
                (self.bin_px_nonpoint if family != "POINT" else self.bin_px) / TILE_PX),
            lambda z: WORLD_LON_DEGREES / (2 ** z) * (TARGET_SIMPLIFY_PX / TILE_PX),
            self.max_features_per_bin,
        )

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
