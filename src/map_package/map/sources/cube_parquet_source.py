"""
Cube aggregation (CubeSource) + parquet storage (ParquetStorageMixin).

Gives the cube's correct zoomed-out filtering (dimensions kept as group keys, so filtering
an aggregated view stays exact) AND parquet's low-RAM streaming reads. This is the answer
for large, high-cardinality (e.g. timestamped) datasets: the single-aggregate parquet path
puts high-card columns in its GROUP BY and barely aggregates them, whereas the cube buckets
them into dimensions and aggregates properly - here without keeping the zoom tables in RAM.
"""

import pandas as pd
import polars as pl
from duckdb import DuckDBPyConnection, DuckDBPyRelation

from map_package.map.sources.cube_source import CubeSource
from map_package.map.sources.parquet_storage import ParquetStorageMixin


class CubeParquetSource(ParquetStorageMixin, CubeSource):
    def __init__(
        self,
        name: str,
        con: DuckDBPyConnection,
        df: pl.DataFrame | pd.DataFrame,
        dimensions: list[str] = None,
        dimension_max_cardinality: int = 50,
        parquet_dir: str = None,
        ram_bounded: bool = False,
        memory_limit: str = "500MB",
        parse_dates: dict = None,
        simplification=None,
    ):
        # storage state before super().__init__ (which builds the cube tables via
        # CubeSource, then calls the mixin's _setup_render to spill them to parquet)
        build_con = self._init_parquet_storage(name, con, parquet_dir, ram_bounded, memory_limit)
        super().__init__(name, build_con, df, dimensions=dimensions,
                         dimension_max_cardinality=dimension_max_cardinality,
                         parse_dates=parse_dates, simplification=simplification)

    def get_data(self, zoom, bounds_wkt: str, filter_sql_string: str = "", weight_sql: str = "1.0") -> DuckDBPyRelation:
        path = self._parquet_for_zoom(zoom)
        x0, x1, y0, y1 = self._viewport_numbers(bounds_wkt)
        bbox = f"xmax >= {x0} AND xmin <= {x1} AND ymax >= {y0} AND ymin <= {y1}"

        # full-resolution parquet (zoomed in past simplification): real geometry, no re-agg
        if self._is_full_res(zoom):
            return self.con.sql(f"""
                SELECT * EXCLUDE (xmin, xmax, ymin, ymax)
                FROM read_parquet('{path}')
                WHERE {bbox}
                {filter_sql_string}
            """)

        # cube parquet: filter dimension rows, then re-aggregate per bin. The stored
        # centroid_lng/lat are each group's count-weighted point, so weighting them by the
        # (time-weighted) count again reproduces the per-bin weighted centroid - no geometry
        # parsing, and the numeric bbox cull keeps row-group pruning. Counts are scaled by
        # the per-bucket time weight (shared with the in-memory cube via _reaggregate_parts).
        parts, nw = self._reaggregate_parts(weight_sql)
        parts.append(f"SUM(centroid_lng * {nw}) / SUM({nw}) AS _cx")
        parts.append(f"SUM(centroid_lat * {nw}) / SUM({nw}) AS _cy")

        return self.con.sql(f"""
            WITH agg AS (
                SELECT {", ".join(parts)}
                FROM read_parquet('{path}')
                WHERE {bbox}
                {filter_sql_string}
                GROUP BY lon_bin, lat_bin
            )
            SELECT
                * EXCLUDE (_cx, _cy),
                ST_AsGeoJSON(ST_Point(_cx, _cy)) AS geometry,
                CAST(0.0 AS DOUBLE) AS area,
                CAST('POINT' AS VARCHAR) AS geom_type,
                _cx AS centroid_lng,
                _cy AS centroid_lat
            FROM agg
        """)
