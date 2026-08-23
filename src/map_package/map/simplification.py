"""
Simplification policies: pluggable strategies that decide, from a one-time scan of a
dataset, HOW MUCH to simplify at each zoom.

A policy maps a `DatasetStats` -> `ZoomPlan` (which zoom levels to pre-simplify, plus the
bin size and polygon tolerance at each zoom). Swapping the policy is how we trial and
benchmark different simplification approaches without touching the sources:

    m.add_data("d", df, storage="cube", simplification=DensityPolicy(target_per_bin=4))

`DensityPolicy` is the default: the amount of simplification is a continuous function of
the dataset's spatial density and the zoom level (no hard dataset-size threshold).
`LegacyPolicy` keeps the old count-heuristic behaviour for comparison.
"""

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable

from map_package.map.config import (
    WORLD_LON_DEGREES, TILE_PX, TARGET_BIN_PX, TARGET_SIMPLIFY_PX, ZOOM_SIMPLIFICATION_STEP,
)


@dataclass
class DatasetStats:
    feature_count: int
    extent_x: float          # degrees of longitude spanned
    extent_y: float          # degrees of latitude spanned
    is_point_like: bool
    median_points: float     # median vertices per geometry
    total_vertices: int


class ZoomPlan:
    """A policy's output: the zoom range to pre-simplify and the per-zoom bin/tolerance."""

    def __init__(self, min_zoom: int, max_zoom: int,
                 bin_length: Callable[[float], float],
                 simplify_tolerance: Callable[[float], float]):
        self.min_zoom = min_zoom
        self.max_zoom = max_zoom
        self._bin_length = bin_length
        self._simplify_tolerance = simplify_tolerance

    def bin_length(self, zoom): return self._bin_length(zoom)
    def simplify_tolerance(self, zoom): return self._simplify_tolerance(zoom)


def tile_bin_length(zoom):
    """Grid cell size (deg lon) for a bin ~TARGET_BIN_PX wide on screen at this zoom."""
    return WORLD_LON_DEGREES / (2 ** zoom) * (TARGET_BIN_PX / TILE_PX)


def tile_simplify_tolerance(zoom):
    """Polygon simplification tolerance (deg lon) ~TARGET_SIMPLIFY_PX on screen."""
    return WORLD_LON_DEGREES / (2 ** zoom) * (TARGET_SIMPLIFY_PX / TILE_PX)


class SimplificationPolicy(ABC):
    @abstractmethod
    def plan(self, stats: DatasetStats) -> ZoomPlan:
        ...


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

    def __init__(self, target_per_bin: float = 4.0, max_zoom_cap: int = 14,
                 target_bin_px: float = None, target_simplify_px: float = None):
        self.target_per_bin = target_per_bin
        self.max_zoom_cap = max_zoom_cap
        # bin/simplify sizes in screen px. Default to the global calibration constants, but
        # let callers pin them so tuning the global TARGET_BIN_PX can't silently change a
        # caller that pinned its own value (and so tests don't depend on the global).
        self.target_bin_px = TARGET_BIN_PX if target_bin_px is None else target_bin_px
        self.target_simplify_px = TARGET_SIMPLIFY_PX if target_simplify_px is None else target_simplify_px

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
        # closures over this policy's px sizes (not the module-level config functions)
        return ZoomPlan(
            0, max_zoom,
            lambda z: WORLD_LON_DEGREES / (2 ** z) * (bin_px / TILE_PX),
            lambda z: WORLD_LON_DEGREES / (2 ** z) * (simplify_px / TILE_PX),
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


class NoSimplification(SimplificationPolicy):
    """Render every feature at all zooms (no aggregation). Good for small datasets or a
    'just show my points' view - the browser renders them directly."""

    def plan(self, stats: DatasetStats) -> ZoomPlan:
        return ZoomPlan(0, 0, tile_bin_length, tile_simplify_tolerance)


POLICIES = {"density": DensityPolicy, "legacy": LegacyPolicy, "none": NoSimplification}
DEFAULT_POLICY = DensityPolicy
