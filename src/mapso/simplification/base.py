"""
Core types shared by every simplification policy: the one-time dataset scan (DatasetStats),
the policy's output (ZoomPlan), the policy interface, and the Web-Mercator tile math that
converts screen-pixel targets into degrees at a given zoom.
"""

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Callable

from mapso.config import (
    WORLD_LON_DEGREES,
    TILE_PX,
    TARGET_BIN_PX,
    TARGET_SIMPLIFY_PX,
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
    """A policy's output: the zoom range to pre-simplify and the per-zoom bin/tolerance."""

    def __init__(
        self,
        min_zoom: int,
        max_zoom: int,
        bin_length: Callable[[float], float],
        simplify_tolerance: Callable[[float], float],
    ):
        self.min_zoom = min_zoom
        self.max_zoom = max_zoom
        self._bin_length = bin_length
        self._simplify_tolerance = simplify_tolerance

    def bin_length(self, zoom):
        return self._bin_length(zoom)

    def simplify_tolerance(self, zoom):
        return self._simplify_tolerance(zoom)


def tile_bin_length(zoom):
    """Grid cell size (deg lon) for a bin ~TARGET_BIN_PX wide on screen at this zoom."""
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
