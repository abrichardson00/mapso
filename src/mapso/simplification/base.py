"""Types shared by every simplification policy, and the tile math from screen px to degrees."""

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

    The bin grid is per geometry family, so `lon_bin`/`lat_bin` are not comparable across
    families.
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
        # keep only the N largest non-point members in a group's drawn union (None = all)
        self.max_features_per_bin = max_features_per_bin
        # False when max_zoom is final (NoSimplification's 0)
        self.deepen_for_clustering = deepen_for_clustering

    def bin_length(self, zoom, family: str = "POINT"):
        return self._bin_length(zoom, family)

    def simplify_tolerance(self, zoom):
        return self._simplify_tolerance(zoom)


FAMILIES = ("POINT", "LINE", "POLYGON", "OTHER")


def tile_bin_length(zoom, family: str = "POINT"):
    """Grid cell size (deg lon) for a bin ~TARGET_BIN_PX wide on screen, for every family."""
    return WORLD_LON_DEGREES / (2**zoom) * (TARGET_BIN_PX / TILE_PX)


def tile_simplify_tolerance(zoom):
    """Polygon simplification tolerance (deg lon) ~TARGET_SIMPLIFY_PX on screen."""
    return WORLD_LON_DEGREES / (2**zoom) * (TARGET_SIMPLIFY_PX / TILE_PX)


class SimplificationPolicy(ABC):
    @abstractmethod
    def plan(self, stats: DatasetStats) -> ZoomPlan: 
        ...


def deepen_max_zoom(max_zoom: int, max_per_bin: int, dense_bin_target: int, max_zoom_cap: int) -> int:
    """Deepen `max_zoom` for clustered data whose densest bin still holds more than
    `dense_bin_target` features (average density understates a dense city)."""
    if max_zoom >= max_zoom_cap or max_per_bin <= dense_bin_target:
        return max_zoom
    extra = math.ceil(0.5 * math.log2(max_per_bin / dense_bin_target))
    return min(max_zoom_cap, max_zoom + extra)
