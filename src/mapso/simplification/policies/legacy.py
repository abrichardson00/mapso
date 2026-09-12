"""LegacyPolicy: the previous count-heuristic behaviour, kept for benchmarking against
DensityPolicy."""

import math

from mapso.simplification.base import (
    DatasetStats,
    SimplificationPolicy,
    ZoomPlan,
    tile_bin_length,
    tile_simplify_tolerance,
)


class LegacyPolicy(SimplificationPolicy):
    """Previous behaviour: a hard size threshold plus a log10(vertex-count) heuristic for
    the top zoom. Kept for benchmarking against DensityPolicy."""

    def __init__(self, simplify_min_features: int = 10_000):
        self.simplify_min_features = simplify_min_features

    def plan(self, stats: DatasetStats) -> ZoomPlan:
        if stats.feature_count <= self.simplify_min_features:
            return ZoomPlan(0, 0, tile_bin_length, tile_simplify_tolerance)
        point_scale = max(1.0, math.log10(max(stats.total_vertices, 1)) - 3)
        if stats.is_point_like:
            return ZoomPlan(0, min(14, 8 + int(point_scale)), tile_bin_length, tile_simplify_tolerance)
        return ZoomPlan(2, min(8, 4 + int(point_scale)), tile_bin_length, tile_simplify_tolerance)
