from maplibre import LayerType
from map_package.map.sources import Source
from map_package.map.layers.layer import Layer


class FillLayer(Layer):

    def __init__(self, source: Source, name: str):
        super().__init__(source, name)

        self.maplibre_layer_name = LayerType.FILL.value
        self.maplibre_layer_type = LayerType.FILL
