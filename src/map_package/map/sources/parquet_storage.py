import os
import tempfile

import duckdb
from duckdb import DuckDBPyConnection
from maplibre.sources import GeoJSONSource

from map_package.map.config import ZOOM_SIMPLIFICATION_STEP
from map_package.map.helpers import GLOBAL_MAP_BOUNDS_WKT


class ParquetStorageMixin:
    """
    A storage backend, independent of the aggregation strategy that builds the per-zoom
    tables. After those tables exist, it writes each to spatially-sorted parquet and drops
    the in-memory copies, so rendering streams from parquet (rows sorted by location, so
    DuckDB prunes row groups outside the viewport) and RAM stays low.

    Mix it into a DuckDBSource subclass: the subclass decides HOW the zoom tables are built
    (single-aggregate vs cube) and HOW get_data reads them back; everything about parquet
    export / storage / the ram-bounded build connection / the selection table lives here so
    both the plain-parquet and cube-parquet sources share it.
    """

    def _init_parquet_storage(self, name: str, con: DuckDBPyConnection, parquet_dir: str,
                              ram_bounded: bool, memory_limit: str) -> DuckDBPyConnection:
        """
        Set up storage state before the (inherited) build runs. Returns the connection the
        build should use: a throwaway memory-capped on-disk DuckDB when ram_bounded, else
        the map's shared connection. Call this before super().__init__.
        """
        self._parquet_dir = parquet_dir or tempfile.mkdtemp(prefix=f"mapsrc_{name}_")
        self._parquet_files: dict = {}
        self._zoom_levels: list[int] = []
        self._map_con = con
        self._ram_bounded = ram_bounded
        self._memory_limit = memory_limit
        self._build_con = self._make_build_con(name) if ram_bounded else None
        return self._build_con if ram_bounded else con

    # ---- ram-bounded build connection (EXPERIMENTAL) -----------------------------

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

    # ---- render setup ------------------------------------------------------------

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
        # `* EXCLUDE (geom, centroid)` keeps whatever aggregation columns the table carries
        # (e.g. the cube's lon_bin/lat_bin/dimensions), which get_data may re-aggregate.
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

    def _is_full_res(self, zoom: int | float) -> bool:
        """True when this zoom renders the full-resolution parquet (no simplified table)."""
        return self.max_zoom_simplified == 0 or zoom > self.max_zoom_simplified or not self._zoom_levels

    def _viewport_numbers(self, bounds_wkt: str):
        """The viewport envelope as plain (x0, x1, y0, y1) - kept numeric so the parquet
        scan stays numeric and row-group pruning can kick in."""
        return self.con.sql(
            f"SELECT ST_XMin(g), ST_XMax(g), ST_YMin(g), ST_YMax(g) "
            f"FROM (SELECT ST_GeomFromText('{bounds_wkt}') AS g)"
        ).fetchone()

    # ---- selection ---------------------------------------------------------------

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
