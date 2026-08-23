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

    def get_data(self, zoom, bounds_wkt: str, filter_sql_string: str = "") -> DuckDBPyRelation:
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
        # centroid_lng/lat are each group's count-weighted point, so weighting them by
        # n_geoms_aggregated again reproduces the exact per-bin weighted centroid - no
        # geometry parsing, and the numeric bbox cull keeps row-group pruning.
        parts = [f"arg_max({d}, n_geoms_aggregated) AS {d}" for d in self._dimensions]
        parts += [f"arg_max({p}, n_geoms_aggregated) AS {p}" for p in self._passthrough]
        for m in self._measures:
            parts.append(f"SUM({m}_sum) AS {m}_sum")
            parts.append(f"SUM({m}_sum) / NULLIF(SUM(n_geoms_aggregated), 0) AS {m}")
        parts.append("CAST(SUM(n_geoms_aggregated) AS BIGINT) AS n_geoms_aggregated")
        parts.append("SUM(centroid_lng * n_geoms_aggregated) / SUM(n_geoms_aggregated) AS _cx")
        parts.append("SUM(centroid_lat * n_geoms_aggregated) / SUM(n_geoms_aggregated) AS _cy")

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
