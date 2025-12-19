import numpy as np
import matplotlib.colors as mcolors
from pypalettes import load_cmap
from maplibre import LayerType
from map.sources.source import Source
from map.layers.point_layer import PointLayer


class HeatmapLayer(PointLayer):
    
    def __init__(self, source: Source, name: str):
        super().__init__(source, name)
        self.maplibre_layer_type = LayerType.HEATMAP

        base_colormap = self.properties['color']['value']
        base_color_by = self.properties['color']['by']
        
        self.properties['color']['maplibre-paint-property'] = self.make_maplibre_color_property(base_colormap, base_color_by)
        
    def make_maplibre_color_property(self, colormap, color_by_col):

        cmap = load_cmap(colormap)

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
