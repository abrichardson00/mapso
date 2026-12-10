from abc import ABC

import numpy as np

from mapso.map.layers.layer import Layer
from mapso.map.sources import Source


class PointLayer(Layer, ABC):

    def __init__(self, source: Source, name: str):
        super().__init__(source, name)

        self.maplibre_source = source.maplibre_centroid_source
        self.use_centroid = True

        self.properties["radius"] = {
            "value": 4,
            "by": "n_geoms_aggregated",
            "to_maplibre_property": self.make_maplibre_radius_property,
        }

    def _add_zoom_scaling_to_radius_property(self, radius_property) -> list:
        # ref_zoom = 10
        # ref_scale = 1.0  # looks "normal" at zoom 10
        return [
            "interpolate",
            ["exponential", 2.0],
            ["zoom"],
            0,
            ["*", 1.0, radius_property],
            20,
            ["*", 50.0, radius_property],
        ]

    def make_maplibre_radius_property(self, radius, radius_by_col) -> list:

        if radius_by_col not in self.source.columns:
            return self._add_zoom_scaling_to_radius_property(radius)

        min_value = self.source.columns[radius_by_col]["min"]
        max_value = self.source.columns[radius_by_col]["max"]

        if min_value is None or max_value is None:
            return self._add_zoom_scaling_to_radius_property(radius)
        elif max_value - min_value < 0.00000001:
            return self._add_zoom_scaling_to_radius_property(radius)

        # radius grows with the column (x1 at its min, x3 at its max), but never below the
        # base radius, so single (count=1) features at full resolution stay visible. Ten
        # stops whatever the column's values: a stop count taken from the max (as this
        # once did) left a column whose max is below 1 with none - an invalid expression.
        paired_list = [
            [float(val), float(radius * (1.0 + 2.0 * (val - min_value) / (max_value - min_value)))]
            for val in np.linspace(min_value, max_value, 10)
        ]

        data_driven_radius = ["interpolate", ["linear"], ["get", radius_by_col]] + [
            item for pair in paired_list for item in pair
        ]

        return self._add_zoom_scaling_to_radius_property(data_driven_radius)
