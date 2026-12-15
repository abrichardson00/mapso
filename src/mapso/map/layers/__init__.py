from .circle_layer import CircleLayer
from .fill_extrusion_layer import FillExtrusionLayer
from .fill_layer import FillLayer
from .heatmap_layer import HeatmapLayer
from .layer import Layer
from .line_layer import LineLayer
from .text_layer import TextLayer

LAYERS: dict[str, type[Layer]] = {
    'fill' : FillLayer,
    'fill extrusion' : FillExtrusionLayer, 
    'line' : LineLayer, 
    'circle' : CircleLayer, 
    'heatmap' : HeatmapLayer, 
    'text' : TextLayer
}

LAYER_TYPES: list[str] = sorted(LAYERS)

__all__ = [
    "Layer",
    "FillLayer",
    "FillExtrusionLayer",
    "LineLayer",
    "CircleLayer",
    "HeatmapLayer",
    "TextLayer",
    "LAYERS",
    "LAYER_TYPES",
]
