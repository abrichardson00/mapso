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
    """
    Pre-simplify from the whole-world view down to the zoom where a screen-bin holds only
    ~`target_per_bin` VERTICES. Below that zoom, detail would overlap on screen anyway, so
    binning + polygon/line simplification is visually lossless; above it, full-resolution
    data is shown.

    The crossover zoom is a smooth function of vertex density D = total_vertices / area:

        vertices_per_bin(z) = D * bin_length(z)^2
        z* solves vertices_per_bin(z*) = target_per_bin
           = log2( (WORLD_LON * TARGET_BIN_PX / TILE_PX) * sqrt(D / target_per_bin) )

    Using VERTICES (not feature count) is what makes this handle geometry complexity: a
    point counts as 1 vertex, so point datasets behave exactly as "features per bin", but a
    handful of many-vertex polygons/lines still triggers simplification (otherwise a sparse
    but vertex-heavy layer renders full resolution and can OOM the browser).

    Sparse/simple data -> low z* -> full detail early (no threshold). Dense/complex data ->
    high z* -> simplified until you zoom in. `target_per_bin` is the dial (higher = tolerate
    more on-screen detail = less simplification).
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
        # bin/simplify sizes in screen px. Default to the global calibration constants, but
        # let callers pin them so tuning the global TARGET_BIN_PX can't silently change a
        # caller that pinned its own value (and so tests don't depend on the global).
        self.target_bin_px = TARGET_BIN_PX if target_bin_px is None else target_bin_px
        self.target_simplify_px = TARGET_SIMPLIFY_PX if target_simplify_px is None else target_simplify_px
        # lines/polygons bin on their own scale. They're far larger than a screen px, so a
        # point-calibrated bin merges almost nothing for them; a coarser non-point bin
        # collapses many segments into fewer unioned features without touching vertex
        # detail (that's TARGET_SIMPLIFY_PX's job). Fallback chain: the explicit param,
        # then a pinned target_bin_px (single-scale shorthand - pins every family, keeping
        # pre-non-point-scale behaviour), then the global TARGET_BIN_PX_NONPOINT default.
        self.target_bin_px_nonpoint = (
            target_bin_px_nonpoint if target_bin_px_nonpoint is not None
            else target_bin_px if target_bin_px is not None
            else TARGET_BIN_PX_NONPOINT
        )
        # per-group detail budget (largest-N members in the drawn union); global default
        self.max_features_per_bin = (MAX_FEATURES_PER_BIN if max_features_per_bin is None
                                     else max_features_per_bin)

    def plan(self, stats: DatasetStats) -> ZoomPlan:
        area = max(stats.extent_x * stats.extent_y, 1e-9)
        # vertex density, so complex geometries simplify even when feature-sparse; points
        # have ~1 vertex each, so point layers behave as before (features per bin).
        density = max(stats.total_vertices, stats.feature_count) / area
        bin_px, simplify_px = self.target_bin_px, self.target_simplify_px
        if density <= 0:
            max_zoom = 0
        else:
            k = WORLD_LON_DEGREES * bin_px / TILE_PX
            z_star = math.log2(max(k * math.sqrt(density / self.target_per_bin), 1.0))
            max_zoom = max(0, min(self.max_zoom_cap, math.ceil(z_star)))
        # non-point families may run their own (usually coarser) grid
        bin_px_nonpoint = self.target_bin_px_nonpoint
        # closures over this policy's px sizes (not the module-level config functions)
        return ZoomPlan(
            0,
            max_zoom,
            lambda z, family="POINT": WORLD_LON_DEGREES / (2**z) * (
                (bin_px_nonpoint if family != "POINT" else bin_px) / TILE_PX
            ),
            lambda z: WORLD_LON_DEGREES / (2**z) * (simplify_px / TILE_PX),
            self.max_features_per_bin,
        )
