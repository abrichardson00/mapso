"""
Simplification policies: pluggable strategies that decide, from a one-time scan of a
dataset, HOW MUCH to simplify at each zoom.

A policy maps a `DatasetStats` -> `ZoomPlan` (which zoom levels to pre-simplify, plus the
per-family bin size - points vs lines/polygons - and polygon tolerance at each zoom).
Swapping the policy is how we trial and benchmark different simplification approaches
without touching the sources:

    m.add_data("d", df, simplification=DensityPolicy(target_per_bin=4))

`DensityPolicy` is the default: the amount of simplification is a continuous function of
the dataset's spatial density and the zoom level (no hard dataset-size threshold).
`LegacyPolicy` keeps the old count-heuristic behaviour for comparison.

`policies/` holds one module per scheme; `backends/` holds the compute engines that
execute a plan against a dataset (the DuckDB stats scan + per-zoom simplification
cascade today; e.g. Spark SQL + Sedona later - essentially the same geometry functions).
"""

from mapso.simplification.base import (
    DatasetStats,
    SimplificationPolicy,
    ZoomPlan,
    deepen_max_zoom,
    tile_bin_length,
    tile_simplify_tolerance,
)
from mapso.simplification.policies import (
    DEFAULT_POLICY,
    POLICIES,
    DensityPolicy,
    LegacyPolicy,
    NoSimplification,
)

__all__ = [
    "DatasetStats",
    "ZoomPlan",
    "SimplificationPolicy",
    "DensityPolicy",
    "LegacyPolicy",
    "NoSimplification",
    "tile_bin_length",
    "tile_simplify_tolerance",
    "deepen_max_zoom",
    "POLICIES",
    "DEFAULT_POLICY",
]
