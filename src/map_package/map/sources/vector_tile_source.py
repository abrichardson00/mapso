from maplibre.sources import VectorTileSource
from map.sources.source import Source
from tile_server import DuckDBTileServer


class VectorTileSource(Source):
    """
    A map data source that connects to a DuckDB table being served as vector tiles
    """

    def __init__(self, tile_server: DuckDBTileServer, name: str):
        super().__init__(name)
        self.maplibre_source_layer_name = name
          
        self.maplibre_source = VectorTileSource(
            tiles=[f"http://127.0.0.1:{tile_server.port}/tiles/{name}/{'{z}'}/{'{x}'}/{'{y}'}.mvt"]
        )

        self.maplibre_centroid_source = VectorTileSource(
            tiles=[f"http://127.0.0.1:{tile_server.port}/tiles/centroids/{name}/{'{z}'}/{'{x}'}/{'{y}'}.mvt"]
        )

        self.run_scan(tile_server, name)
