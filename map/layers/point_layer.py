import numpy as np
from map.sources.source import Source
from map.layers.layer import Layer
from abc import ABC


class PointLayer(Layer, ABC):

    def __init__(self, source: Source, name: str):
        super().__init__(source, name)

        self.maplibre_source = source.maplibre_centroid_source
        self.use_centroid = True

        self.properties['radius'] = {
            'value' : 4,
            'by' : 'n_geoms_aggregated', 
            'to_maplibre_property' : self.make_maplibre_radius_property
        }

    def make_maplibre_radius_property(self, radius, radius_by_col) -> list:
        
        if radius_by_col not in self.source.columns:
            return radius

        min_value = self.source.columns[radius_by_col]['min']
        max_value = self.source.columns[radius_by_col]['max']

        if min_value is None or max_value is None:
            return radius
        elif max_value - min_value < 0.00000001:
            return radius

        paired_list = [
            [float(val), float((((val - min_value) / (max_value - min_value)) + (1.0 / min(max_value, 10))) * radius)]
            for val in np.linspace(
                min_value,
                max_value,
                min(max_value, 10), 
                endpoint=False
            )
        ]

        return [
            'interpolate', 
            ['linear'],
            ['get', radius_by_col]
        ] + [
            item for pair in paired_list for item in pair
        ]
