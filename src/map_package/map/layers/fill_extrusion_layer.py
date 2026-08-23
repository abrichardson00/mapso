from maplibre import LayerType
from map_package.map.sources import Source
from map_package.map.layers.fill_layer import FillLayer


class FillExtrusionLayer(FillLayer):

    def __init__(self, source: Source, name: str):
        super().__init__(source, name)
        
        self.maplibre_layer_name = LayerType.FILL_EXTRUSION.value
        self.maplibre_layer_type = LayerType.FILL_EXTRUSION

        self.properties['height'] = {
            'value': ..., 
            'by': ..., 
            'maplibre-paint_property': self.make_maplibre_height_property(..., ...)
        }

    def make_maplibre_height_property(self, height: float, height_by_col: str) -> list: 
        pass
