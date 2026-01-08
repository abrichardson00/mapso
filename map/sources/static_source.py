import polars as pl
from maplibre.sources import VectorTileSource
from map.sources.source import Source
from duckdb_tile_server.duckdb_tile_server import DuckDBTileServer
from config import DUCKDB_NUMERIC_TYPES, DUCKDB_TIMESTAMP_TYPES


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

        # with tile_server.connect() as con:
        # 
        #     table_columns = con.sql(
        #         f"""
        #         SELECT column_name, data_type
        #         FROM information_schema.columns
        #         WHERE table_name = '{name}'
        #         ORDER BY ordinal_position;"""
        #     ).pl()
        # 
        #     for row in table_columns.iter_rows(named=True):
        #         col = row["column_name"]
        #         self.columns[col] = {}
        #         if row["data_type"] == "VARCHAR":
        #             self.columns[col]["data_type"] = row["data_type"]
        #             distinct_vals = con.sql(
        #                 f"SELECT DISTINCT {col} FROM {name} WHERE {col} IS NOT NULL ORDER BY {col}"
        #             ).pl()[col]
        #             if len(distinct_vals) <= 500:
        #                 self.columns[col]["distinct_values"] = distinct_vals
        #                 self.columns[col]["colormap"] = {
        #                     distinct_vals[i]: i / len(distinct_vals) for i in range(len(distinct_vals))
        #                 }
        #                 self.columns[col]["default_filter_type"] = "multiselect"
        #             else:
        #                 self.columns[col]["default_filter_type"] = "equals"
        # 
        #         if row["data_type"] in DUCKDB_NUMERIC_TYPES or row["data_type"] in DUCKDB_TIMESTAMP_TYPES:
        # 
        #             self.columns[col]["data_type"] = row["data_type"]
        # 
        #             min_value = (
        #                 con.sql(
        #                     f"SELECT MIN({col}) AS {col} FROM {name} WHERE (NOT isnan({col})) AND ({col} IS NOT NULL)"
        #                 )
        #                 .pl()[col]
        #                 .item(0)
        #             )
        #             min_value_most_agged = (
        #                 con.sql(
        #                     f"SELECT MIN({col}) AS {col} FROM zooms.{name}_{tile_server.min_zoom_simplified} WHERE (NOT isnan({col})) AND ({col} IS NOT NULL)"
        #                 )
        #                 .pl()[col]
        #                 .item(0)
        #             )
        #             min_value = min(min_value, min_value_most_agged)
        #             self.columns[col]["min"] = min_value
        # 
        #             max_value = (
        #                 con.sql(
        #                     f"SELECT MAX({col}) AS {col} FROM {name} WHERE (NOT isnan({col})) AND ({col} IS NOT NULL)"
        #                 )
        #                 .pl()[col]
        #                 .item(0)
        #             )
        #             max_value_most_agged = (
        #                 con.sql(
        #                     f"SELECT MAX({col}) AS {col} FROM zooms.{name}_{tile_server.min_zoom_simplified} WHERE (NOT isnan({col})) AND ({col} IS NOT NULL)"
        #                 )
        #                 .pl()[col]
        #                 .item(0)
        #             )
        #             max_value = max(max_value, max_value_most_agged)
        #             self.columns[col]["max"] = max_value
        # 
        #             if max_value is not None and min_value is not None:
        # 
        #                 if row["data_type"] in DUCKDB_NUMERIC_TYPES:
        #                     dist = max_value - min_value
        #                     if dist > 0.00000001:
        # 
        #                         bin_size = 100
        #                         if col == "n_geoms_aggregated":
        #                             self.columns[col]["histogram"] = pl.from_dict(
        #                                 {col: [i + min_value for i in range(dist)], "count": [1 for i in range(dist)]}
        #                             )
        #                         else:
        #                             self.columns[col]["histogram"] = con.sql(
        #                                 f"""--sql
        #                                 WITH with_bins AS (
        #                                     SELECT
        #                                         FLOOR({bin_size} * ({col} - {min_value}) / ({dist})) AS bin,
        #                                         ((FLOOR({bin_size} * ({col} - {min_value}) / ({dist})) / {bin_size}) * {dist}) + {min_value} AS {col}
        #                                     FROM {name}     
        #                                 )
        #                                                                                                             
        #                                 SELECT FIRST({col}) AS {col}, COUNT(*) AS count FROM with_bins GROUP BY bin ORDER BY {col}
        #                             """
        #                             ).pl()
        # 
        #                         self.columns[col]["normalize_mapping"] = lambda x: (x - min_value) / (
        #                             max_value - min_value
        #                         )
        #                         self.columns[col]["default_filter_type"] = "range"
        # 
        #                 # if row['data_type'] in DUCKDB_TIMESTAMP_TYPES:
        #                 #     ...
        # 
        #     # info on geometry types
        #     distinct_vals_df = con.execute(f"SELECT geom_type, COUNT(*) AS cnt FROM {name} GROUP BY geom_type").pl()
        #     distinct_vals_df = distinct_vals_df.with_columns(
        #         pl.col("geom_type").str.strip_prefix("MULTI").alias("geom_type")
        #     )
        #     distinct_vals_df = distinct_vals_df.group_by("geom_type").agg(pl.col("cnt").sum())
        #     distinct_vals_df = distinct_vals_df.sort("cnt", descending=True)
        # 
        #     self.geometry_types = dict(zip(distinct_vals_df["geom_type"].to_list(), distinct_vals_df["cnt"].to_list()))
