from maplibre import LayerType

from mapso.map.layers.point_layer import PointLayer
from mapso.map.sources import Source


class CircleLayer(PointLayer):
    
    def __init__(self, source: Source, name: str):
        super().__init__(source, name)

        self.maplibre_layer_name = LayerType.CIRCLE.value
        self.maplibre_layer_type = LayerType.CIRCLE
