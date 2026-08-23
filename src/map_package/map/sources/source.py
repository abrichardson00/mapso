import pandas as pd
import polars as pl
import duckdb
from duckdb import DuckDBPyConnection
from abc import ABC
from map_package.config import DUCKDB_GEOM_TYPES_TO_DEFAULT_LAYER, DUCKDB_GEOM_TYPES_TO_POSSIBLE_LAYER_VIA_CENTROID, DUCKDB_NUMERIC_TYPES, DUCKDB_TIMESTAMP_TYPES
from map_package.logs import LOGGER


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

    def run_scan(self, df: pl.DataFrame | pd.DataFrame):
        """
        Scan a dataframe to populate column statistics (min/max, distinct values,
        histograms, default filter type) and geometry types.

        :param df: The dataframe to scan.
        :type df: pl.DataFrame | pd.DataFrame
        """
        if df is None:
            raise ValueError("No data was provided")

        con = duckdb.connect()
        con.execute("INSTALL spatial; LOAD spatial; SET arrow_large_buffer_size=true;")
        name = "df"

        with con:

            # table_columns = con.sql(
            #     f"""
            #     SELECT column_name, data_type
            #     FROM information_schema.columns
            #     WHERE table_name = '{name}'
            #     ORDER BY ordinal_position;"""
            # ).pl()

            table_columns = con.sql(f"DESCRIBE {name}").pl()[['column_name', 'column_type']].rename({'column_type' : 'data_type'})

            LOGGER.debug("table columns: %s", table_columns)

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

                    is_timestamp = row["data_type"] in DUCKDB_TIMESTAMP_TYPES
                    self.columns[col]["data_type"] = row["data_type"]

                    # isnan is only defined for floats, so only apply it to numeric columns
                    not_null = f"{col} IS NOT NULL" if is_timestamp else f"(NOT isnan({col})) AND ({col} IS NOT NULL)"

                    min_value = con.sql(f"SELECT MIN({col}) AS {col} FROM {name} WHERE {not_null}").pl()[col].item(0)
                    self.columns[col]["min"] = min_value
                    max_value = con.sql(f"SELECT MAX({col}) AS {col} FROM {name} WHERE {not_null}").pl()[col].item(0)
                    self.columns[col]["max"] = max_value

                    bin_size = 100
                    if max_value is not None and min_value is not None and max_value != min_value:

                        if is_timestamp:
                            # bucket on epoch seconds, then convert bin centres back to timestamps
                            self.columns[col]["histogram"] = con.sql(f"""--sql
                                WITH bounds AS (
                                    SELECT epoch(MIN({col})) AS mn, epoch(MAX({col})) AS mx
                                    FROM {name} WHERE {col} IS NOT NULL
                                ),
                                with_bins AS (
                                    SELECT
                                        FLOOR({bin_size} * (epoch({col}) - mn) / (mx - mn)) AS bin,
                                        CAST(to_timestamp(((FLOOR({bin_size} * (epoch({col}) - mn) / (mx - mn)) / {bin_size}) * (mx - mn)) + mn) AS TIMESTAMP) AS {col}
                                    FROM {name}, bounds WHERE {col} IS NOT NULL
                                )
                                SELECT FIRST({col}) AS {col}, COUNT(*) AS count FROM with_bins GROUP BY bin ORDER BY {col}
                            """).pl()
                            self.columns[col]["default_filter_type"] = "range"

                        else:
                            dist = max_value - min_value
                            if dist > 0.00000001:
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

            # info on geometry types
            distinct_vals_df = con.execute(f"SELECT geom_type, COUNT(*) AS cnt FROM {name} GROUP BY geom_type").pl()
            distinct_vals_df = distinct_vals_df.with_columns(
                pl.col("geom_type").str.strip_prefix("MULTI").alias("geom_type")
            )
            distinct_vals_df = distinct_vals_df.group_by("geom_type").agg(pl.col("cnt").sum())
            distinct_vals_df = distinct_vals_df.sort("cnt", descending=True)

            self.geometry_types = dict(zip(distinct_vals_df["geom_type"].to_list(), distinct_vals_df["cnt"].to_list()))
        LOGGER.debug("scanned columns: %s", self.columns)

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
