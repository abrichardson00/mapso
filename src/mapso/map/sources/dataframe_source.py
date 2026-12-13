"""
DataFrameSource: a small, un-tiled source whose whole dataset is pushed to the map as one
GeoJSON FeatureCollection, and can be replaced any time with ``set_data``. It shares the
input resolver and geometry detection with ParquetSource (so it accepts the same inputs:
frames, files, queries...) and the same GeoJSON assembly and column statistics - it just
skips the zoom pyramid, which is why it is only for small data.

The current data is also kept as a table on the map's connection (`table`: the columns
plus real `geom` / `centroid` GEOMETRY), so the selections - click, drawn polygon,
viewport - run on a dynamic source exactly as they do on a built one.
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
        self.table = f"_mapso_dynamic_{name}"
        self.has_data = False
        # an empty FeatureCollection, not {}: MapLibre rejects {} ("not a valid GeoJSON
        # object") for a layer shown before set_data
        empty = {"type": "FeatureCollection", "features": []}
        self.maplibre_source = GeoJSONSource(data=empty)
        self.maplibre_centroid_source = GeoJSONSource(data=dict(empty))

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

            con.execute(f"""
                CREATE OR REPLACE TABLE {self.table} AS
                SELECT * EXCLUDE ({"geom, centroid" if "centroid" in relation.columns else "geom"}),
                       geom, ST_Centroid(geom) AS centroid
                FROM ({relation.sql_query()})
                WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
            """)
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
        self.has_data = True
        LOGGER.debug("%s: dynamic data set (%d features)", self.name, frame.height)

    # ---- selection (the same hooks ParquetSource offers; mixins/selection.py) ---------

    def _require_data(self):
        if not self.has_data:
            raise ValueError(f"dynamic source {self.name!r} has no data yet: call "
                             f"set_data({self.name!r}, ...) first")

    def selection_sql(self):
        """Selections on a dynamic source run on DuckDB's spatial extension."""
        from mapso.map.selection_sql import SpatialSelectionSQL

        return SpatialSelectionSQL()

    def table_to_fetch(self, zoom=None, bbox=None) -> str:
        """The table holding the current data (there is one resolution, so `zoom` and
        `bbox` are ignored)."""
        self._require_data()
        return self.table

    def get_full_resolution_data(self, bounds_wkt: str, filter_sql_string: str = ""):
        """Every feature intersecting `bounds_wkt`, as a lazy relation (geometry as WKT,
        like the other selections)."""
        self._require_data()
        return self.con.sql(f"""
            SELECT * EXCLUDE (geom, centroid),
                   ST_AsText(geom) AS geom, ST_AsText(centroid) AS centroid
            FROM {self.table}
            WHERE ST_Intersects(geom, ST_GeomFromText('{bounds_wkt}'))
            {filter_sql_string}
        """)

    def get_data(self, zoom, bounds_wkt: str, filter_sql_string: str = "", *_args):
        """As get_full_resolution_data: a dynamic source has no coarser levels."""
        if not self.has_data:  # e.g. the empty schema add_dynamic_data starts from
            return self.con.sql("SELECT NULL::VARCHAR AS geom, NULL::VARCHAR AS centroid LIMIT 0")
        return self.get_full_resolution_data(bounds_wkt, filter_sql_string)
