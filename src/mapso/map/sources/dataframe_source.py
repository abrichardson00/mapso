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
from mapso.map import helpers
from mapso.map.inputs import detect_geometry, resolve, resolve_geometry
from mapso.map.sources.parquet.render import geojson_collections
from mapso.map.sources.parquet.stats import scan_column_stats
from mapso.map.sources.parquet.storage import geojson_sql
from mapso.map.sources.source import Source
from mapso.map.sources.tileset import WKB_TO_GEOJSON

EMPTY_GEOM = "POLYGON EMPTY"
# columns the source derives itself (the table's geometry, the pushed frame's extras): an
# input column of one of these names is dropped when the data is empty (with rows, the
# geometry resolver consumes the geometry column)
_DERIVED = ("geom", "centroid", "geometry", "centroid_lng", "centroid_lat",
            "n_geoms_aggregated", "area", "geom_type")


class DataFrameSource(Source):
    """A map data source whose data can be updated via its set_data() method."""

    def __init__(self, name: str, con: DuckDBPyConnection | None = None):
        super().__init__(name)
        if con is None:
            con = duckdb.connect()
            con.execute("SET arrow_large_buffer_size=true;")
        # without the spatial extension (Pyodide), geometry is shapely behind arrow UDFs
        # and core DuckDB's GEOMETRY type (shapely_geometry.py)
        self.spatial = helpers.spatial_available()
        self.con = helpers.ensure_spatial(con) if self.spatial else con
        self.table = f"_mapso_dynamic_{name}"
        self.has_data = False
        # an empty FeatureCollection, not {}: MapLibre rejects {} ("not a valid GeoJSON
        # object") for a layer shown before set_data
        empty = {"type": "FeatureCollection", "features": []}
        self.maplibre_source = GeoJSONSource(data=empty)
        self.maplibre_centroid_source = GeoJSONSource(data=dict(empty))

    def _set_data(self, data, geometry=None, crs=None):
        """Replace the source's data with `data` (anything add_data accepts), or empty it
        with None - keeping its columns, so layers styled or labelled by one keep working.
        Only DynamicDataFrameSource exposes this publicly."""
        con = self.con
        if data is None:
            self._empty_table()
        else:
            data_input = resolve(data, con)
            from_sql = data_input.from_sql(con)
            try:
                if self.spatial:
                    self._create_table_spatial(data_input, from_sql, geometry, crs)
                else:
                    self._create_table_shapely(data_input, from_sql, geometry, crs)
            finally:
                data_input.release(con)
        if self.spatial:
            frame_sql = f"""
                SELECT
                    * EXCLUDE (geom, centroid),
                    {geojson_sql('geom')} AS geometry,
                    ST_X(centroid) AS centroid_lng,
                    ST_Y(centroid) AS centroid_lat,
                    1 AS n_geoms_aggregated,
                    ST_Area_Spheroid(geom) AS area,
                    CAST(ST_GeometryType(geom) AS VARCHAR) AS geom_type
                FROM {self.table}
            """
        else:
            frame_sql = f"""
                SELECT
                    * EXCLUDE (geom, centroid),
                    {WKB_TO_GEOJSON}(ST_AsWKB(geom)) AS geometry,
                    mapso_x(ST_AsWKB(centroid)) AS centroid_lng,
                    mapso_y(ST_AsWKB(centroid)) AS centroid_lat,
                    1 AS n_geoms_aggregated,
                    NULL::DOUBLE AS area,  -- (a geodesic area needs spatial)
                    mapso_geom_type(ST_AsWKB(geom)) AS geom_type
                FROM {self.table}
            """

        # the stats scan reads a DuckDB table, not the polars frame registered back: in
        # Pyodide polars' to_arrow panics ("capacity overflow") on these frames
        view = f"_mapso_dyn_{self.name}"
        con.execute(f"CREATE OR REPLACE TEMP TABLE {view} AS {frame_sql}")
        try:
            self.columns, self.geometry_types = scan_column_stats(
                con, view, None, f"DESCRIBE SELECT * FROM {view}",
                {"geometry", "centroid_lng", "centroid_lat"},
            )
            frame = con.sql(f"SELECT * FROM {view}").pl()
        finally:
            con.execute(f"DROP TABLE IF EXISTS {view}")

        self.data_geojson, self.data_centroid_geojson = geojson_collections(frame)
        self.data_schema = frame.schema
        self.has_data = True
        LOGGER.debug("%s: dynamic data set (%d features)", self.name, frame.height)

    @staticmethod
    def _star(columns, exclude) -> str:
        """`* EXCLUDE (...)` for the names of `exclude` present in `columns`, else `*`."""
        names = [c for c in exclude if c in columns]
        return "* EXCLUDE (" + ", ".join('"' + c.replace('"', '""') + '"' for c in names) + ")" \
            if names else "*"

    def _empty_geometry_sql(self) -> str:
        """An empty geometry, as this source's geometry path writes it."""
        if self.spatial:
            return f"ST_GeomFromText('{EMPTY_GEOM}')"
        from mapso.map.shapely_geometry import register_geometry_functions

        register_geometry_functions(self.con)
        return f"ST_GeomFromWKB(mapso_wkt_to_wkb('{EMPTY_GEOM}'))"

    def _empty_table(self, from_sql: str | None = None, columns=()):
        """Make the table empty, with the columns of `from_sql` (an empty input: there is
        no sample to detect its geometry from, so every column is kept but the derived
        names), or - with no `from_sql` - the columns it has now."""
        con = self.con
        exists = con.sql(f"SELECT count(*) FROM duckdb_tables() "
                         f"WHERE table_name = '{self.table}'").fetchone()[0]
        if from_sql is None and exists:
            con.execute(f"CREATE OR REPLACE TABLE {self.table} AS "
                        f"SELECT * FROM {self.table} LIMIT 0")
            return
        star = self._star(columns, _DERIVED) if from_sql is not None else None
        geom = self._empty_geometry_sql()
        select = (f"SELECT {star}, {geom} AS geom, {geom} AS centroid FROM {from_sql}"
                  if from_sql is not None else f"SELECT {geom} AS geom, {geom} AS centroid")
        con.execute(f"CREATE OR REPLACE TABLE {self.table} AS {select} LIMIT 0")

    def _create_table_spatial(self, data_input, from_sql, geometry, crs):
        con = self.con
        if data_input.row_count(con) == 0:
            self._empty_table(from_sql, [c for c, _ in data_input.schema(con)])
            return
        schema = data_input.schema(con)
        spec = resolve_geometry(con, from_sql, schema, geometry=geometry, crs=crs)
        star = self._star([c for c, _ in schema], spec.consumed)
        relation = con.sql(f"SELECT {star}, {spec.expr} AS geom FROM {from_sql}")
        con.execute(f"""
            CREATE OR REPLACE TABLE {self.table} AS
            SELECT {self._star(relation.columns, ("geom", "centroid"))},
                   geom, ST_Centroid(geom) AS centroid
            FROM ({relation.sql_query()})
            WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
        """)

    def _create_table_shapely(self, data_input, from_sql, geometry, crs):
        """As _create_table_spatial, with the geometry decoded by shapely: the table holds
        core GEOMETRY columns, which ShapelySelectionSQL reads back as WKB."""
        from mapso.map.shapely_geometry import register_geometry_functions, wkb_sql

        con = self.con
        register_geometry_functions(con)
        if data_input.row_count(con) == 0:
            self._empty_table(from_sql, [c for c, _ in data_input.schema(con)])
            return
        schema = data_input.schema(con)
        spec = detect_geometry(con, from_sql, schema, geometry=geometry, crs=crs)
        star = self._star([c for c, _ in schema], spec.consumed)
        relation = con.sql(f"SELECT {star}, {wkb_sql(spec, dict(schema))} AS __wkb FROM {from_sql}")
        con.execute(f"""
            CREATE OR REPLACE TABLE {self.table} AS
            SELECT {self._star(relation.columns, ("__wkb", "geom", "centroid"))},
                   ST_GeomFromWKB(__wkb) AS geom,
                   ST_GeomFromWKB(mapso_centroid_wkb(__wkb)) AS centroid
            FROM ({relation.sql_query()})
            WHERE __wkb IS NOT NULL AND NOT mapso_is_empty(__wkb)
        """)

    # ---- selection (the same hooks ParquetSource offers; mixins/selection.py) ---------

    def _require_data(self):
        if not self.has_data:
            raise ValueError(f"dynamic source {self.name!r} has no data yet: call "
                             f"set_data({self.name!r}, ...) first")

    def selection_sql(self):
        """Selections on a dynamic source run on DuckDB's spatial extension, or on shapely
        where it has none (the table's GEOMETRY columns are core DuckDB's either way)."""
        from mapso.map.selection_sql import ShapelySelectionSQL, SpatialSelectionSQL

        return SpatialSelectionSQL() if self.spatial else ShapelySelectionSQL()

    def table_to_fetch(self, zoom=None, bbox=None) -> str:
        """The table holding the current data (there is one resolution, so `zoom` and
        `bbox` are ignored)."""
        self._require_data()
        return self.table

    def get_full_resolution_data(self, bounds_wkt: str, filter_sql_string: str = ""):
        """Every feature intersecting `bounds_wkt`, as a lazy relation (geometry as WKT,
        like the other selections)."""
        self._require_data()
        geo = self.selection_sql()
        geo.prepare(self.con)
        return self.con.sql(f"""
            SELECT * EXCLUDE (geom, centroid),
                   {geo.as_wkt("geom")} AS geom, {geo.as_wkt("centroid")} AS centroid
            FROM {self.table}
            WHERE {geo.intersects("geom", bounds_wkt)}
            {filter_sql_string}
        """)

    def get_data(self, zoom, bounds_wkt: str, filter_sql_string: str = "", *_args):
        """As get_full_resolution_data: a dynamic source has no coarser levels."""
        if not self.has_data:  # e.g. the empty schema add_dynamic_data starts from
            return self.con.sql("SELECT NULL::VARCHAR AS geom, NULL::VARCHAR AS centroid LIMIT 0")
        return self.get_full_resolution_data(bounds_wkt, filter_sql_string)
