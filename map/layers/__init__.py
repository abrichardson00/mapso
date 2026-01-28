from typing import Type
from .layer import Layer
from .circle_layer import CircleLayer
from .heatmap_layer import HeatmapLayer
from .text_layer import TextLayer
from .line_layer import LineLayer
from .fill_layer import FillLayer
from .fill_extrusion_layer import FillExtrusionLayer

LAYERS: dict[str, Type[Layer]] = {
    'fill' : FillLayer,
    'fill extrusion' : FillExtrusionLayer, 
    'line' : LineLayer, 
    'circle' : CircleLayer, 
    'heatmap' : HeatmapLayer, 
    'text' : TextLayer
}

LAYER_TYPES: list[Layer] = sorted(list(LAYERS.keys()))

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
