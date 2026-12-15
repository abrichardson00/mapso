"""
Simplification policies decide how much to simplify at each zoom: a policy maps
`DatasetStats` to a `ZoomPlan` (zoom levels, bin sizes, tolerances). `backends/` run it.

    m.add_data("d", df, simplification=DensityPolicy(target_per_bin=4))

`DensityPolicy` (the default) scales simplification with spatial density and zoom;
`LegacyPolicy` is the old count heuristic, for comparison.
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
