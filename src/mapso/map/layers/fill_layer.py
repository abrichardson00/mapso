from maplibre import LayerType

from mapso.map.layers.layer import Layer
from mapso.map.sources import Source


class FillLayer(Layer):

    def __init__(self, source: Source, name: str):
        super().__init__(source, name)

        self.maplibre_layer_name = LayerType.FILL.value
        self.maplibre_layer_type = LayerType.FILL
