from maplibre.sources import VectorTileSource
from map.sources.source import Source
from duckdb_tile_server.duckdb_tile_server import DuckDBTileServer


class StaticSource(Source):

    def __init__(self, tile_server: DuckDBTileServer, name: str):
        super().__init__(name)

        self.maplibre_source = VectorTileSource(
            tiles=[f"http://127.0.0.1:{tile_server.port}/tiles/{name}/{'{z}'}/{'{x}'}/{'{y}'}.mvt"]
        )

        self.maplibre_centroid_source = VectorTileSource(
            tiles=[f"http://127.0.0.1:{tile_server.port}/tiles/centroids/{name}/{'{z}'}/{'{x}'}/{'{y}'}.mvt"]
        )

        self.run_scan(tile_server, name)
