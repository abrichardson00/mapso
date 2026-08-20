import os
import tempfile

import duckdb
import pandas as pd
import polars as pl
from duckdb import DuckDBPyConnection, DuckDBPyRelation
from maplibre.sources import GeoJSONSource

from map.config import ZOOM_SIMPLIFICATION_STEP
from map.helpers import GLOBAL_MAP_BOUNDS_WKT
from map.sources.duckdb_source import DuckDBSource


class ParquetSource(DuckDBSource):
    """
    Like DuckDBSource, but after building the per-zoom simplified tables it writes them
    to spatially-sorted parquet files, then drops the in-memory tables. This keeps RAM
    low: rendering streams from parquet, and because rows are sorted by location, DuckDB
    skips row groups outside the viewport instead of scanning the whole file.

    Rendering uses a numeric bbox cull + the pre-stored GeoJSON text (no geometry ops).
    The occasional drawn-polygon selection reconstructs real geometry from that text.
    """

    def __init__(
        self,
        name: str,
        con: DuckDBPyConnection,
        df: pl.DataFrame | pd.DataFrame,
        parquet_dir: str = None,
        ram_bounded: bool = False,
        memory_limit: str = "500MB",
    ):
        # set before super().__init__, which calls _setup_render() (our override)
        self._parquet_dir = parquet_dir or tempfile.mkdtemp(prefix=f"mapsrc_{name}_")
        self._parquet_files: dict = {}
        self._zoom_levels: list[int] = []

        # EXPERIMENTAL (may be removed): when ram_bounded, build the heavy simplified
        # tables in a throwaway on-disk DuckDB with a memory cap so peak RAM during
        # generation stays bounded (DuckDB spills to the db file) and the map's shared
        # in-memory connection never holds them. Otherwise build in the map connection.
        self._map_con = con
        self._ram_bounded = ram_bounded
        self._memory_limit = memory_limit
        self._build_con = self._make_build_con(name) if ram_bounded else None

        super().__init__(name, self._build_con if ram_bounded else con, df)

    def _make_build_con(self, name: str) -> DuckDBPyConnection:
        self._build_db_path = os.path.join(self._parquet_dir, f"_build_{name}.ddb")
        con = duckdb.connect(self._build_db_path)
        con.execute("INSTALL spatial; LOAD spatial; SET arrow_large_buffer_size=true;")
        con.execute(f"SET memory_limit='{self._memory_limit}';")
        con.execute("CREATE SCHEMA IF NOT EXISTS zooms;")
        return con

    def _discard_build_db(self):
        for suffix in ("", ".wal"):
            try:
                os.remove(self._build_db_path + suffix)
            except OSError:
                pass

    def _setup_render(self):
        self._export_parquet()
        if self._ram_bounded:
            self._build_con.close()
            self._discard_build_db()
            self.con = self._map_con  # reads/selections now run on the map connection
        else:
            self._drop_tables()
        initial_data = self.get_data(0, GLOBAL_MAP_BOUNDS_WKT)
        self.set_geojson_data(initial_data)
        self.maplibre_source = GeoJSONSource(data=self.data_geojson)
        self.maplibre_centroid_source = GeoJSONSource(data=self.data_centroid_geojson)

    # ---- export / storage --------------------------------------------------------

    def _discover_zoom_levels(self) -> list[int]:
        rows = self.con.sql(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'zooms'"
        ).fetchall()
        prefix = self.name + "_"
        levels = [int(t[len(prefix):]) for (t,) in rows if t.startswith(prefix) and t[len(prefix):].isdigit()]
        return sorted(levels)

    def _write_parquet(self, table: str, path: str):
        # ORDER BY location so parquet row-group min/max on the bbox columns are tight,
        # which is what lets viewport queries skip row groups instead of full-scanning.
        self.con.execute(f"""
            COPY (
                SELECT
                    * EXCLUDE (geom, centroid),
                    ST_AsGeoJSON(geom) AS geometry,
                    ST_XMin(geom) AS xmin, ST_XMax(geom) AS xmax,
                    ST_YMin(geom) AS ymin, ST_YMax(geom) AS ymax,
                    ST_X(centroid) AS centroid_lng, ST_Y(centroid) AS centroid_lat
                FROM {table}
                WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                ORDER BY ST_Y(centroid), ST_X(centroid)
            ) TO '{path}' (FORMAT PARQUET);
        """)

    def _export_parquet(self):
        src_dir = os.path.join(self._parquet_dir, self.name)
        os.makedirs(src_dir, exist_ok=True)
        self._zoom_levels = self._discover_zoom_levels()

        full_path = os.path.join(src_dir, "full.parquet")
        self._write_parquet(self.name, full_path)
        self._parquet_files["full"] = full_path

        for zoom in self._zoom_levels:
            path = os.path.join(src_dir, f"z{zoom}.parquet")
            self._write_parquet(f"zooms.{self.name}_{zoom}", path)
            self._parquet_files[zoom] = path

    def _drop_tables(self):
        self.con.execute(f"DROP TABLE IF EXISTS {self.name}")
        for zoom in self._zoom_levels:
            self.con.execute(f"DROP TABLE IF EXISTS zooms.{self.name}_{zoom}")

    def _parquet_for_zoom(self, zoom: int | float) -> str:
        if self.max_zoom_simplified == 0 or zoom > self.max_zoom_simplified or not self._zoom_levels:
            return self._parquet_files["full"]
        target = max((int(zoom) // ZOOM_SIMPLIFICATION_STEP) * ZOOM_SIMPLIFICATION_STEP, self.min_zoom_simplified)
        available = [z for z in self._zoom_levels if z <= target] or self._zoom_levels
        return self._parquet_files[max(available)]

    # ---- read paths --------------------------------------------------------------

    def get_data(self, zoom: int | float, bounds_wkt: str, filter_sql_string: str = "") -> DuckDBPyRelation:
        path = self._parquet_for_zoom(zoom)

        # viewport envelope as plain numbers; the data scan itself stays numeric so
        # row-group pruning can kick in (no spatial op touches the parquet rows).
        x0, x1, y0, y1 = self.con.sql(
            f"SELECT ST_XMin(g), ST_XMax(g), ST_YMin(g), ST_YMax(g) "
            f"FROM (SELECT ST_GeomFromText('{bounds_wkt}') AS g)"
        ).fetchone()

        return self.con.sql(f"""
            SELECT * EXCLUDE (xmin, xmax, ymin, ymax)
            FROM read_parquet('{path}')
            WHERE xmax >= {x0} AND xmin <= {x1} AND ymax >= {y0} AND ymin <= {y1}
            {filter_sql_string}
        """)

    def table_to_fetch(self, zoom: int | float) -> str:
        # used by the drawn-polygon selection path, which needs real geometry - so
        # rebuild geom/centroid from the stored text here (the re-parse only happens
        # for selections, not for every render).
        path = self._parquet_for_zoom(zoom)
        return (
            "(SELECT * EXCLUDE (geometry, xmin, xmax, ymin, ymax, centroid_lng, centroid_lat), "
            "ST_GeomFromGeoJSON(geometry) AS geom, ST_Point(centroid_lng, centroid_lat) AS centroid "
            f"FROM read_parquet('{path}'))"
        )

    # set_geojson_data is inherited from DuckDBSource: both backends now return the same
    # (geometry-text + centroid_lng/lat) shape, so the FeatureCollection assembler is shared.
