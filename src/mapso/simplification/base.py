"""
Core types shared by every simplification policy: the one-time dataset scan (DatasetStats),
the policy's output (ZoomPlan), the policy interface, and the Web-Mercator tile math that
converts screen-pixel targets into degrees at a given zoom.
"""

import math
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass

from mapso.config import (
    TARGET_BIN_PX,
    TARGET_SIMPLIFY_PX,
    TILE_PX,
    WORLD_LON_DEGREES,
)


@dataclass
class DatasetStats:
    feature_count: int
    extent_x: float  # degrees of longitude spanned
    extent_y: float  # degrees of latitude spanned
    is_point_like: bool
    median_points: float  # median vertices per geometry
    total_vertices: int


class ZoomPlan:
    """A policy's output: the zoom range to pre-simplify and the per-zoom bin/tolerance.

    The bin grid is per geometry family: point features bin on the ``POINT`` scale,
    lines/polygons on their own (usually coarser) scale, so a plan can merge line/polygon
    fragments more aggressively without touching point behaviour. `lon_bin`/`lat_bin`
    values are family-local grid indices - never comparable across families.
    """

    def __init__(
        self,
        min_zoom: int,
        max_zoom: int,
        bin_length: Callable[..., float],
        simplify_tolerance: Callable[[float], float],
        max_features_per_bin: int | None = None,
        deepen_for_clustering: bool = True,
    ):
        self.min_zoom = min_zoom
        self.max_zoom = max_zoom
        self._bin_length = bin_length
        self._simplify_tolerance = simplify_tolerance
        # optional per-group detail budget: only the N largest non-point members join the
        # drawn union (counts/measures still cover every member); None = keep all
        self.max_features_per_bin = max_features_per_bin
        # whether the source may push `max_zoom` deeper when the densest bin at it still
        # holds many features. Policies that state a FINAL max zoom (e.g. NoSimplification's
        # 0 = always full resolution) opt out, so the deepener can't override their intent.
        self.deepen_for_clustering = deepen_for_clustering

    def bin_length(self, zoom, family: str = "POINT"):
        return self._bin_length(zoom, family)

    def simplify_tolerance(self, zoom):
        return self._simplify_tolerance(zoom)


# the coarse geometry families (see the backend _family_expr mapping), in the order
# per-family values are supplied / consumed
FAMILIES = ("POINT", "LINE", "POLYGON", "OTHER")


def tile_bin_length(zoom, family: str = "POINT"):
    """Grid cell size (deg lon) for a bin ~TARGET_BIN_PX wide on screen at this zoom.
    `family` is part of the ZoomPlan signature; this global helper uses one scale for all
    families (per-family scales are a DensityPolicy feature)."""
    return WORLD_LON_DEGREES / (2**zoom) * (TARGET_BIN_PX / TILE_PX)


def tile_simplify_tolerance(zoom):
    """Polygon simplification tolerance (deg lon) ~TARGET_SIMPLIFY_PX on screen."""
    return WORLD_LON_DEGREES / (2**zoom) * (TARGET_SIMPLIFY_PX / TILE_PX)


class SimplificationPolicy(ABC):
    @abstractmethod
    def plan(self, stats: DatasetStats) -> ZoomPlan: 
        ...


def deepen_max_zoom(max_zoom: int, max_per_bin: int, dense_bin_target: int, max_zoom_cap: int) -> int:
    """
    Clustering deepening, shared by every compute backend: a policy's max zoom is driven
    by the dataset's AVERAGE spatial density, which is far too shallow for clustered data
    (a dense city looks sparse averaged over the globe). If the densest bin at the chosen
    max zoom still holds more than `dense_bin_target` features, push the max zoom deeper
    (so tiles keep binning the dense regions) - capped, and a no-op for sparse data, which
    measures ~1 per bin.
    """
    if max_zoom >= max_zoom_cap or max_per_bin <= dense_bin_target:
        return max_zoom
    extra = math.ceil(0.5 * math.log2(max_per_bin / dense_bin_target))
    return min(max_zoom_cap, max_zoom + extra)
