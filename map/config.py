# from map.layers.fill_extrusion_layer import FillExtrusionLayer
# from map.layers.fill_layer import FillLayer
# from map.layers.line_layer import LineLayer
# from map.layers.circle_layer import CircleLayer
# from map.layers.heatmap_layer import HeatmapLayer

from map.filters.range_filter import RangeFilter

# from maplibre import LayerType

COLORMAPS = ["Amethyst", "Andri", "Anemone", "Antique", "Apricot", "Archambault"]

# LAYER_TYPES_DICT = {'fill' : LayerType.FILL, 'line' : LayerType.LINE, 'circle' : LayerType.CIRCLE, 'heatmap' : LayerType.HEATMAP}
# LAYER_TYPES_DICT = {
#     'fill' : FillLayer,
#     'fill extrusion' : FillExtrusionLayer, 
#     'line' : LineLayer, 
#     'circle' : CircleLayer, 
#     'heatmap' : HeatmapLayer
# }

FILTER_TYPES_DICT = {
    'range' : RangeFilter
}

# LAYER_TYPES = sorted(list(LAYER_TYPES_DICT.keys()))
FILTER_TYPES = sorted(list(FILTER_TYPES_DICT.keys()))
