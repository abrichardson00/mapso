from abc import ABC

from mapso.config import (
    DUCKDB_GEOM_TYPES_TO_DEFAULT_LAYER,
    DUCKDB_GEOM_TYPES_TO_POSSIBLE_LAYER_VIA_CENTROID,
)


class Source(ABC):
    """
    Base class for a data source on the map.

    Every source exposes ``columns`` (per-column stats layers and filters read - see
    ``mapso.map.sources.parquet.stats.scan_column_stats``) and ``geometry_types`` (a
    census of the geometry types present), plus the GeoJSON currently on its layers
    (``data_geojson`` / ``data_centroid_geojson``) and that data's polars ``schema``.
    """

    def __init__(self, name: str):
        self.name = name
        self.centroid_name = f"centroid_{name}"
        self.maplibre_source_layer_name = None  # Only required by vector tile sources as these can be multi source/layer

        self.columns: dict = {}  # populated by the source's column scan
        self.geometry_types: dict = {}  # populated by the source's column scan
        self.data_geojson: dict = {"type": "FeatureCollection", "features": []}
        self.data_centroid_geojson: dict = {"type": "FeatureCollection", "features": []}
        self.data_schema = None

    @property
    def schema(self):
        """The polars schema of the data currently on the source's layers."""
        return self.data_schema

    def propose_layer_type(self) -> str:
        most_common_geom_type = max(self.geometry_types, key=self.geometry_types.get)
        return DUCKDB_GEOM_TYPES_TO_DEFAULT_LAYER[most_common_geom_type]

    def possible_layer_types(self) -> list:
        """
        Returns list of possible layer types, starting with the proposed layer type
        """
        possible_types = []
        for g in list(self.geometry_types):
            possible_types += DUCKDB_GEOM_TYPES_TO_POSSIBLE_LAYER_VIA_CENTROID[g]
        possible_types = sorted(set(possible_types))

        default_type = self.propose_layer_type()
        if default_type in possible_types:
            possible_types.remove(default_type)
            return [default_type] + possible_types
        return possible_types
