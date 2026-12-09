"""
DataFrameSource: a small, un-tiled source whose whole dataset is pushed to the map as one
GeoJSON FeatureCollection, and can be replaced any time with ``set_data``. It shares the
input resolver and geometry detection with ParquetSource (so it accepts the same inputs:
frames, files, queries...) and the same GeoJSON assembly and column statistics - it just
skips the zoom pyramid, which is why it is only for small data.
"""

from __future__ import annotations

import duckdb
from duckdb import DuckDBPyConnection
from maplibre.sources import GeoJSONSource

from mapso.logs import LOGGER
from mapso.map.helpers import ensure_spatial
from mapso.map.inputs import resolve, resolve_geometry
from mapso.map.sources.parquet.render import geojson_collections
from mapso.map.sources.parquet.stats import scan_column_stats
from mapso.map.sources.parquet.storage import geojson_sql
from mapso.map.sources.source import Source

EMPTY_GEOM = "POLYGON EMPTY"


class DataFrameSource(Source):
    """A map data source whose data can be updated via its set_data() method."""

    def __init__(self, name: str, con: DuckDBPyConnection | None = None):
        super().__init__(name)
        if con is None:
            con = duckdb.connect()
            con.execute("SET arrow_large_buffer_size=true;")
        self.con = ensure_spatial(con)
        self.maplibre_source = GeoJSONSource(data={})
        self.maplibre_centroid_source = GeoJSONSource(data={})

    def _set_data(self, data, geometry=None, crs=None):
        """Replace the source's data with `data` (anything add_data accepts). Only
        DynamicDataFrameSource exposes this publicly."""
        con = self.con
        data_input = resolve(data, con)
        from_sql = data_input.from_sql(con)
        try:
            if data_input.row_count(con) == 0:
                relation = con.sql(f"SELECT ST_GeomFromText('{EMPTY_GEOM}') AS geom")
            else:
                spec = resolve_geometry(con, from_sql, data_input.schema(con), geometry=geometry, crs=crs)
                exclude = ", ".join('"' + c + '"' for c in spec.consumed)
                star = f"* EXCLUDE ({exclude})" if exclude else "*"
                relation = con.sql(f"SELECT {star}, {spec.expr} AS geom FROM {from_sql}")

            frame = con.sql(f"""
                SELECT
                    * EXCLUDE (geom),
                    {geojson_sql('geom')} AS geometry,
                    ST_X(ST_Centroid(geom)) AS centroid_lng,
                    ST_Y(ST_Centroid(geom)) AS centroid_lat,
                    1 AS n_geoms_aggregated,
                    ST_Area_Spheroid(geom) AS area,
                    CAST(ST_GeometryType(geom) AS VARCHAR) AS geom_type
                FROM ({relation.sql_query()})
                WHERE geom IS NOT NULL
            """).pl()
        finally:
            data_input.release(con)

        view = f"_mapso_dyn_{self.name}"
        con.register(view, frame)
        try:
            self.columns, self.geometry_types = scan_column_stats(
                con, view, None, f"DESCRIBE SELECT * FROM {view}",
                {"geometry", "centroid_lng", "centroid_lat"},
            )
        finally:
            con.unregister(view)

        self.data_geojson, self.data_centroid_geojson = geojson_collections(frame)
        self.data_schema = frame.schema
        LOGGER.debug("%s: dynamic data set (%d features)", self.name, frame.height)
