"""NoSimplification: render every feature at all zooms (no aggregation)."""

from mapso.simplification.base import (
    DatasetStats,
    SimplificationPolicy,
    ZoomPlan,
    tile_bin_length,
    tile_simplify_tolerance,
)


class NoSimplification(SimplificationPolicy):
    """Render every feature at all zooms (no aggregation). Good for small datasets or a
    'just show my points' view - the browser renders them directly."""

    def plan(self, stats: DatasetStats) -> ZoomPlan:
        # 0/0 = no pre-simplified tiles, every render streams the full-resolution parquet.
        # Opt out of clustering deepening: it would probe the densest zoom-0 bin and, for
        # any dataset with >8 features in one ~1.4-degree cell, silently build an
        # aggregated pyramid - defeating the point of the policy.
        return ZoomPlan(0, 0, tile_bin_length, tile_simplify_tolerance,
                        deepen_for_clustering=False)
