import pandas as pd
import polars as pl
from duckdb import DuckDBPyConnection, DuckDBPyRelation

from map_package.map.sources.duckdb_source import DuckDBSource
from map_package.map.sources.parquet_storage import ParquetStorageMixin


class ParquetSource(ParquetStorageMixin, DuckDBSource):
    """
    Single-aggregate zoom generation (like DuckDBSource), but the per-zoom tables are
    spilled to spatially-sorted parquet and the in-memory tables dropped (see
    ParquetStorageMixin). Rendering streams from parquet with a numeric bbox cull and the
    pre-stored GeoJSON text; drawn-polygon selections reconstruct real geometry from it.
    """

    def __init__(
        self,
        name: str,
        con: DuckDBPyConnection,
        df: pl.DataFrame | pd.DataFrame,
        parquet_dir: str = None,
        ram_bounded: bool = False,
        memory_limit: str = "500MB",
        parse_dates: dict = None,
        simplification=None,
    ):
        # set up storage before super().__init__ (which builds tables then calls our
        # _setup_render); build on the ram-bounded connection when requested
        build_con = self._init_parquet_storage(name, con, parquet_dir, ram_bounded, memory_limit)
        super().__init__(name, build_con, df, parse_dates=parse_dates, simplification=simplification)

    def get_data(self, zoom: int | float, bounds_wkt: str, filter_sql_string: str = "",
                 weight_sql: str = "1.0") -> DuckDBPyRelation:
        # weight_sql is a cube-only concern (re-aggregation); single-aggregate parquet reads
        # pre-aggregated rows as-is, so it's ignored here.
        path = self._parquet_for_zoom(zoom)
        x0, x1, y0, y1 = self._viewport_numbers(bounds_wkt)

        # the scan stays numeric (no spatial op touches parquet rows) so row groups
        # outside the viewport are pruned rather than scanned
        return self.con.sql(f"""
            SELECT * EXCLUDE (xmin, xmax, ymin, ymax)
            FROM read_parquet('{path}')
            WHERE xmax >= {x0} AND xmin <= {x1} AND ymax >= {y0} AND ymin <= {y1}
            {filter_sql_string}
        """)

    # set_geojson_data / table_to_fetch are inherited (mixin + DuckDBSource): both backends
    # return the same (geometry-text + centroid_lng/lat) shape, so the assembler is shared.
