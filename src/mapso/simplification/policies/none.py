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
        return ZoomPlan(0, 0, tile_bin_length, tile_simplify_tolerance)
