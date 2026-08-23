import numpy as np
from maplibre import LayerType
from map_package.map.sources import Source
from map_package.map.layers.fill_layer import FillLayer


class FillExtrusionLayer(FillLayer):

    def __init__(self, source: Source, name: str):
        super().__init__(source, name)

        self.maplibre_layer_name = LayerType.FILL_EXTRUSION.value
        self.maplibre_layer_type = LayerType.FILL_EXTRUSION

        self.properties['height'] = {
            'value': 1000,
            'by': None,
            'to_maplibre_property': self.make_maplibre_height_property,
        }

    def make_maplibre_height_property(self, height, height_by_col=None) -> list | float:
        if height_by_col is None or height_by_col not in self.source.columns:
            return height

        min_value = self.source.columns[height_by_col].get('min')
        max_value = self.source.columns[height_by_col].get('max')

        if min_value is None or max_value is None or (max_value - min_value) < 0.00000001:
            return height

        # scale height with the column, from ~0 at min to `height` at max
        paired_list = [
            [float(val), float(((val - min_value) / (max_value - min_value)) * height)]
            for val in np.linspace(min_value, max_value, 10)
        ]
        return [
            'interpolate',
            ['linear'],
            ['get', height_by_col],
        ] + [item for pair in paired_list for item in pair]
