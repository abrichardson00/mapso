import matplotlib.colors as mcolors
import numpy as np
from maplibre import LayerType

from mapso.map.helpers import resolve_cmap
from mapso.map.layers.point_layer import PointLayer
from mapso.map.sources import Source


class HeatmapLayer(PointLayer):
    
    def __init__(self, source: Source, name: str):
        super().__init__(source, name)

        self.maplibre_layer_name = LayerType.HEATMAP.value
        self.maplibre_layer_type = LayerType.HEATMAP

        self.properties['color']['to_maplibre_property'] = self.make_maplibre_color_property
        
        self.properties['weight'] = {
            'value' : 4,
            'by' : None,
            'to_maplibre_property' : self.make_heatmap_weight_property  # (colormap, color_by_col)
        }

    def make_maplibre_color_property(self, colormap, color_by_col):

        cmap = resolve_cmap(colormap)  # a name or a blend (a list of colours)

        def set_color_alpha(color, val):
            color = (color[0], color[1], color[2], val)
            return color

        paired_list = [
            [float(val), mcolors.to_hex(set_color_alpha(cmap(val), val), keep_alpha=True)]
            for val in np.linspace(0, 1, 10, endpoint=True)
        ]
        color_property = [
            'interpolate',
            ['linear'],
            ['heatmap-density']  # ['*', ['get', color_by_col], ['get', 'n_geoms_aggregated'] if color_by_col != 'n_geoms_aggregated' else 1, ['heatmap-density']]
        ] + [
            item for pair in paired_list for item in pair
        ]
        return color_property
    
    def make_heatmap_weight_property(self, weight, weight_by_col):
        if weight_by_col not in self.source.columns:
            return weight

        min_value = self.source.columns[weight_by_col]['min']
        max_value = self.source.columns[weight_by_col]['max']

        if min_value is None or max_value is None:
            return weight
        elif max_value - min_value < 0.00000001:
            return weight

        paired_list = [
            [float(val), float(((val - min_value) / (max_value - min_value)) * weight)]
            for val in np.linspace(
                min_value,
                max_value,
                10
            )
        ]

        return [
            'interpolate', 
            ['linear'],
            ['get', weight_by_col]
        ] + [item for pair in paired_list for item in pair]
            
