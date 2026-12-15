"""DensityPolicy: the default policy - simplification as a continuous function of the
dataset's spatial (vertex) density."""

import math

from mapso.config import (
    MAX_FEATURES_PER_BIN,
    TARGET_BIN_PX,
    TARGET_BIN_PX_NONPOINT,
    TARGET_SIMPLIFY_PX,
    TILE_PX,
    WORLD_LON_DEGREES,
)
from mapso.simplification.base import DatasetStats, SimplificationPolicy, ZoomPlan


class DensityPolicy(SimplificationPolicy):
    """Pre-simplify down to the zoom where a screen bin holds ~`target_per_bin` vertices.

    With vertex density D = total_vertices / area, the crossover zoom is

        z* = log2( (WORLD_LON * TARGET_BIN_PX / TILE_PX) * sqrt(D / target_per_bin) )

    Counting vertices rather than features means a few very complex polygons still get
    simplified. A higher `target_per_bin` means less simplification.
    """

    def __init__(
        self,
        target_per_bin: float = 4.0,
        max_zoom_cap: int = 14,
        target_bin_px: float | None = None,
        target_simplify_px: float | None = None,
        target_bin_px_nonpoint: float | None = None,
        max_features_per_bin: int | None = None,
    ):
        self.target_per_bin = target_per_bin
        self.max_zoom_cap = max_zoom_cap
        # screen px; None = the global calibration constants
        self.target_bin_px = TARGET_BIN_PX if target_bin_px is None else target_bin_px
        self.target_simplify_px = TARGET_SIMPLIFY_PX if target_simplify_px is None else target_simplify_px
        # lines/polygons bin on their own scale; a pinned target_bin_px pins every family
        self.target_bin_px_nonpoint = (
            target_bin_px_nonpoint if target_bin_px_nonpoint is not None
            else target_bin_px if target_bin_px is not None
            else TARGET_BIN_PX_NONPOINT
        )
        self.max_features_per_bin = (MAX_FEATURES_PER_BIN if max_features_per_bin is None
                                     else max_features_per_bin)

    def plan(self, stats: DatasetStats) -> ZoomPlan:
        area = max(stats.extent_x * stats.extent_y, 1e-9)
        density = max(stats.total_vertices, stats.feature_count) / area
        bin_px, simplify_px = self.target_bin_px, self.target_simplify_px
        if density <= 0:
            max_zoom = 0
        else:
            k = WORLD_LON_DEGREES * bin_px / TILE_PX
            z_star = math.log2(max(k * math.sqrt(density / self.target_per_bin), 1.0))
            max_zoom = max(0, min(self.max_zoom_cap, math.ceil(z_star)))
        bin_px_nonpoint = self.target_bin_px_nonpoint
        return ZoomPlan(
            0,
            max_zoom,
            lambda z, family="POINT": WORLD_LON_DEGREES / (2**z) * (
                (bin_px_nonpoint if family != "POINT" else bin_px) / TILE_PX
            ),
            lambda z: WORLD_LON_DEGREES / (2**z) * (simplify_px / TILE_PX),
            self.max_features_per_bin,
        )
