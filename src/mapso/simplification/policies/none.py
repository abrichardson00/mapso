"""NoSimplification: render every feature at all zooms (no aggregation)."""

from mapso.simplification.base import (
    DatasetStats,
    SimplificationPolicy,
    ZoomPlan,
    tile_bin_length,
    tile_simplify_tolerance,
)


class NoSimplification(SimplificationPolicy):
    """Render every feature at all zooms (no aggregation). Good for small datasets."""

    def plan(self, stats: DatasetStats) -> ZoomPlan:
        # No tiles; clustering deepening would otherwise quietly build a pyramid.
        return ZoomPlan(0, 0, tile_bin_length, tile_simplify_tolerance,
                        deepen_for_clustering=False)
