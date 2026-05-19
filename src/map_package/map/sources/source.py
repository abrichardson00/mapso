import pandas as pd
import polars as pl
import duckdb
from duckdb import DuckDBPyConnection
from tile_server import DuckDBTileServer
from abc import ABC
from config import DUCKDB_GEOM_TYPES_TO_DEFAULT_LAYER, DUCKDB_GEOM_TYPES_TO_POSSIBLE_LAYER_VIA_CENTROID, DUCKDB_NUMERIC_TYPES, DUCKDB_TIMESTAMP_TYPES


class Source(ABC):
    """
    Base class for a data source on the map
    """

    def __init__(self, name: str):
        self.name = name 
        self.centroid_name = f"centroid_{name}"
        self.maplibre_source_layer_name = None  # Only required by vector tile sources as these can be multi source/layer 
        
        self.columns = {}  # will be populated by child class using run_scan
        self.geometry_types = {}  # will be populated by child class using run_scan

    def run_scan(self, tile_server: DuckDBTileServer = None, con: DuckDBPyConnection = None, name: str = None, df: pl.DataFrame | pd.DataFrame = None):
        """
        Scan a source table - either a table added to a DuckDBTileServer if 'tile_server' and table 'name' are provided, 
        or scan a dataframe if 'df' provided.
        
        :param tile_server: the maps internal tile server (optional)
        :type tile_server: DuckDBTileServer
        :param name: table name in the tile server to scan (optional)
        :type name: str
        :param df: A dataframe to scan instead of tile server table (optional)
        :type df: pl.DataFrame | pd.DataFrame
        """
        
        if tile_server is None and df is not None:
            if df is None:
                raise ValueError('No data was provided')
            con = duckdb.connect()
            con.execute("INSTALL spatial; LOAD spatial; SET arrow_large_buffer_size=true;")
            name = "df"
        elif tile_server is not None:
            con = tile_server.connect()
            
        print(self.columns)

        with con:

            # table_columns = con.sql(
            #     f"""
            #     SELECT column_name, data_type
            #     FROM information_schema.columns
            #     WHERE table_name = '{name}'
            #     ORDER BY ordinal_position;"""
            # ).pl()

            table_columns = con.sql(f"DESCRIBE {name}").pl()[['column_name', 'column_type']].rename({'column_type' : 'data_type'})

            if df is not None: 
                print(df.columns)
            print(table_columns)

            for row in table_columns.iter_rows(named=True):
                col = row["column_name"]
                self.columns[col] = {}
                if row["data_type"] == "VARCHAR":
                    self.columns[col]["data_type"] = row["data_type"]
                    distinct_vals = con.sql(
                        f"SELECT DISTINCT {col} FROM {name} WHERE {col} IS NOT NULL ORDER BY {col}"
                    ).pl()[col]
                    if len(distinct_vals) <= 500:
                        self.columns[col]["distinct_values"] = distinct_vals
                        self.columns[col]["colormap"] = {
                            distinct_vals[i]: i / len(distinct_vals) for i in range(len(distinct_vals))
                        }
                        self.columns[col]["default_filter_type"] = "multiselect"
                    else:
                        self.columns[col]["default_filter_type"] = "equals"

                if row["data_type"] in DUCKDB_NUMERIC_TYPES or row["data_type"] in DUCKDB_TIMESTAMP_TYPES:

                    self.columns[col]["data_type"] = row["data_type"]

                    min_value = (
                        con.sql(
                            f"SELECT MIN({col}) AS {col} FROM {name} WHERE (NOT isnan({col})) AND ({col} IS NOT NULL)"
                        )
                        .pl()[col]
                        .item(0)
                    )

                    if tile_server is not None:
                        min_value_most_agged = (
                            con.sql(
                                f"SELECT MIN({col}) AS {col} FROM zooms.{name}_{tile_server.min_zoom_simplified} WHERE (NOT isnan({col})) AND ({col} IS NOT NULL)"
                            )
                            .pl()[col]
                            .item(0)
                        )
                        min_value = min(min_value, min_value_most_agged)

                    self.columns[col]["min"] = min_value

                    max_value = (
                        con.sql(
                            f"SELECT MAX({col}) AS {col} FROM {name} WHERE (NOT isnan({col})) AND ({col} IS NOT NULL)"
                        )
                        .pl()[col]
                        .item(0)
                    )

                    if tile_server is not None:
                        max_value_most_agged = (
                            con.sql(
                                f"SELECT MAX({col}) AS {col} FROM zooms.{name}_{tile_server.min_zoom_simplified} WHERE (NOT isnan({col})) AND ({col} IS NOT NULL)"
                            )
                            .pl()[col]
                            .item(0)
                        )
                        max_value = max(max_value, max_value_most_agged)
                    self.columns[col]["max"] = max_value

                    if max_value is not None and min_value is not None:

                        if row["data_type"] in DUCKDB_NUMERIC_TYPES:
                            dist = max_value - min_value
                            if dist > 0.00000001:

                                bin_size = 100
                                if col == "n_geoms_aggregated":
                                    self.columns[col]["histogram"] = pl.from_dict(
                                        {col: [i + min_value for i in range(dist)], "count": [1 for i in range(dist)]}
                                    )
                                else:
                                    self.columns[col]["histogram"] = con.sql(
                                        f"""--sql
                                        WITH with_bins AS (
                                            SELECT
                                                FLOOR({bin_size} * ({col} - {min_value}) / ({dist})) AS bin,
                                                ((FLOOR({bin_size} * ({col} - {min_value}) / ({dist})) / {bin_size}) * {dist}) + {min_value} AS {col}
                                            FROM {name}     
                                        )
                                                                                                                    
                                        SELECT FIRST({col}) AS {col}, COUNT(*) AS count FROM with_bins GROUP BY bin ORDER BY {col}
                                        """
                                    ).pl()

                                self.columns[col]["normalize_mapping"] = lambda x: (x - min_value) / (
                                    max_value - min_value
                                )
                                self.columns[col]["default_filter_type"] = "range"

                        # TODO: 
                        # if row['data_type'] in DUCKDB_TIMESTAMP_TYPES:
                        #     ...

            # info on geometry types
            distinct_vals_df = con.execute(f"SELECT geom_type, COUNT(*) AS cnt FROM {name} GROUP BY geom_type").pl()
            distinct_vals_df = distinct_vals_df.with_columns(
                pl.col("geom_type").str.strip_prefix("MULTI").alias("geom_type")
            )
            distinct_vals_df = distinct_vals_df.group_by("geom_type").agg(pl.col("cnt").sum())
            distinct_vals_df = distinct_vals_df.sort("cnt", descending=True)

            self.geometry_types = dict(zip(distinct_vals_df["geom_type"].to_list(), distinct_vals_df["cnt"].to_list()))
        print(self.columns)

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
        possible_types = sorted(list(set(possible_types)))

        default_type = self.propose_layer_type()
        if default_type in possible_types:
            possible_types.remove(default_type)
            return [default_type] + possible_types
        return possible_types
