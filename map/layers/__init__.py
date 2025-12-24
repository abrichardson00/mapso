from .layer import Layer
from .point_layer import PointLayer
from .circle_layer import CircleLayer
from .heatmap_layer import HeatmapLayer
from .line_layer import LineLayer
from .fill_layer import FillLayer
from .fill_extrusion_layer import FillExtrusionLayer

LAYERS = {
    'fill' : FillLayer,
    'fill extrusion' : FillExtrusionLayer, 
    'line' : LineLayer, 
    'circle' : CircleLayer, 
    'heatmap' : HeatmapLayer
}

LAYER_TYPES = sorted(list(LAYERS.keys()))