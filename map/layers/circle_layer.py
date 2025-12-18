from map.sources.source import Source
from map.layers.point_layer import PointLayer


class Circle(PointLayer):
    
    def __init__(self, source: Source, name: str):
        super().__init__(source, name)
