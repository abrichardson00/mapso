from .layer import Layer
from .circle_layer import CircleLayer
from .heatmap_layer import HeatmapLayer
from .text_layer import TextLayer
from .line_layer import LineLayer
from .fill_layer import FillLayer
from .fill_extrusion_layer import FillExtrusionLayer

LAYERS: dict[str, Layer] = {
    'fill' : FillLayer,
    'fill extrusion' : FillExtrusionLayer, 
    'line' : LineLayer, 
    'circle' : CircleLayer, 
    'heatmap' : HeatmapLayer, 
    'text' : TextLayer
}

LAYER_TYPES: list[Layer] = sorted(list(LAYERS.keys()))
