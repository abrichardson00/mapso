import numpy as np
from maplibre import LayerType

from mapso.map.layers.layer import Layer
from mapso.map.sources import Source


class LineLayer(Layer):
    
    def __init__(self, source: Source, name: str):
        super().__init__(source, name)

        self.maplibre_layer_name = LayerType.LINE.value
        self.maplibre_layer_type = LayerType.LINE

        self.properties['width'] = {
            'value': 2,
            'by': None,
            'to_maplibre_property': self.make_maplibre_width_property
        }

    def make_maplibre_width_property(self, width, width_by_col=None):   

        if width_by_col is None or width_by_col not in self.source.columns:
            return width
        
        min_value, max_value = None, None
        if 'min' in self.source.columns[width_by_col] and 'max' in self.source.columns[width_by_col]:
            min_value = self.source.columns[width_by_col]['min']
            max_value = self.source.columns[width_by_col]['max']

        if min_value is None or max_value is None:
            return width
        elif max_value - min_value < 0.00000001:
            return width
    
        # from 20% of the width at the column's min (not 0: those lines would vanish) to
        # the full width at its max
        paired_list = [
            [float(val), float((0.2 + 0.8 * (val - min_value) / (max_value - min_value)) * width)]
            for val in np.linspace(
                min_value,
                max_value,
                10
            )
        ]

        return [
            'interpolate', 
            ['linear'],
            ['get', width_by_col]
        ] + [item for pair in paired_list for item in pair]
