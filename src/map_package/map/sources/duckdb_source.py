import polars as pl
import pandas as pd
import geopandas as gpd
import math
from duckdb import DuckDBPyConnection, DuckDBPyRelation
from datetime import datetime
from maplibre.sources import GeoJSONSource
from maplibre.utils import geopandas_to_geojson
from shapely import wkt
from map.sources.source import Source
from tile_server.duckdb_tile_server import preprocess_df
from map.helpers import GLOBAL_MAP_BOUNDS_WKT
from config import (
    DUCKDB_GEOM_TYPES_TO_DEFAULT_LAYER,
    DUCKDB_GEOM_TYPES_TO_POSSIBLE_LAYER_VIA_CENTROID,
    DUCKDB_NUMERIC_TYPES,
    DUCKDB_TIMESTAMP_TYPES,
)
from map.config import ZOOM_SIMPLIFICATION_STEP

MVT_EXTENT = 4096
WEB_MERCATOR_EXTENT = 20037508.342789244


def preprocess_for_json(data: pd.DataFrame):
    """We turn data into GeoJSON sources - but timestamp or ndarray type cant be in JSON :("""

    datetime_cols = data.select_dtypes(include=["datetime64[ns]", "datetime64[ns, UTC]"])
    for col in datetime_cols:
        data[col] = data[col].apply(lambda x: datetime.strftime(x, format="%Y-%m-%d"))

    object_cols = data.select_dtypes(include=["object"]).columns.tolist()
    for col in object_cols:
        if col not in ["geom", "centroid"]:
            data[col] = data[col].apply(lambda x: str(x))
        else:
            data[col] = data[col].apply(wkt.loads)
    return data


def to_geojson_dict(data: pd.DataFrame, geom_col: str = "geom"):
    data = preprocess_for_json(data.copy())
    data_gpd = gpd.GeoDataFrame(data, geometry="geom")
    data_gpd.set_crs(epsg=4326, inplace=True)
    return data_gpd


class DuckDBSource(Source):
    """
    A map data source whose data can be updated via its set_data() method
    """

    def __init__(self, name: str, con: DuckDBPyConnection, df: pl.DataFrame | pd.DataFrame):
        super().__init__(name)
        # self.maplibre_source = GeoJSONSource(data={})
        # self.maplibre_centroid_source = GeoJSONSource(data={})
        self.con = con

        # TODO: scan the dataset and determine how much simplification is needed
        # self.min_zoom_simplified = MIN_ZOOM_SIMPLIFIED
        # self.max_zoom_simplified = MAX_ZOOM_SIMPLIFIED

        self._cleanup_existing_tables()
        self._add_data(df)
        self._scan_data()
        self._generate_simplified_tables()
        # initial state just the most simplified view for whole world
        initial_data = self.get_data(0, GLOBAL_MAP_BOUNDS_WKT)
        self.set_geojson_data(initial_data)
        self.maplibre_source = GeoJSONSource(data=self.data_geojson)
        self.maplibre_centroid_source = GeoJSONSource(data=self.data_centroid_geojson)

        print(f"Running run_scan")
        self.scan_columns()

    def _cleanup_existing_tables(self):

        self.con.execute(f"DROP TABLE IF EXISTS {self.name};")

        # Drop any previously simplified zoom tables for this dataset
        existing = self.con.sql("""
            SELECT table_name FROM information_schema.tables
            WHERE table_schema = 'zooms'
        """).fetchall()

        for (table_name,) in existing:
            # Match tables of the form {self.name}_{some_int}
            suffix = table_name[len(self.name) + 1 :]
            if table_name.startswith(self.name + "_") and suffix.isdigit():
                self.con.execute(f"DROP TABLE IF EXISTS zooms.{table_name};")

    def _add_data(self, df: pl.DataFrame):

        print("preprocessing dataframe")
        df_preprocessed = preprocess_df(df)

        print(df_preprocessed.columns)

        self.con.execute(f"""
            CREATE TABLE {self.name} AS (
                WITH geom_table AS (
                    SELECT
                        * EXCLUDE geom, 
                        ST_GeomFromText(geom) AS geom
                    FROM df_preprocessed
                )
                SELECT
                    *, 
                    ST_Centroid(geom) AS centroid, 
                    ST_Area_Spheroid(geom) AS area,
                    1 AS n_geoms_aggregated,
                    CAST(ST_GeometryType(geom) AS VARCHAR) AS geom_type
                FROM geom_table
            );""")
        self.con.execute(f"CREATE INDEX {self.name}_idx ON {self.name} USING RTREE (geom);")

    def _scan_data(self):
        """
        Called by add data, determine how strongly we need to approximate the geometry and at which zooms
        """
        # Use a sample for expensive aggregations to avoid OOM on large datasets
        result = self.con.sql(f"""
            WITH sampled AS (
                SELECT geom FROM {self.name}
                WHERE geom IS NOT NULL
                USING SAMPLE 10000 ROWS
            )
            SELECT 
                PERCENTILE_CONT(0.5) WITHIN GROUP 
                    (ORDER BY ST_NPoints(geom))                              AS median_points_per_geom,
                ST_XMax(ST_Extent_Agg(geom)) - ST_XMin(ST_Extent_Agg(geom)) AS extent_x,
                ST_YMax(ST_Extent_Agg(geom)) - ST_YMin(ST_Extent_Agg(geom)) AS extent_y
            FROM sampled
        """).fetchone()

        median_points, extent_x, extent_y = result

        # Get exact total points separately — ST_NPoints sum is lightweight
        total_points = self.con.sql(f"""
            SELECT SUM(ST_NPoints(geom)) FROM {self.name} WHERE geom IS NOT NULL
        """).fetchone()[0] or 0

        median_points = median_points or 1.0
        extent_x = extent_x or 1.0
        extent_y = extent_y or 1.0
        extent = max(extent_x, extent_y)

        self.is_point_like = median_points < 2.0
        extent_scale = max(0.5, min(4.0, extent / 90.0))

        point_scale = max(1.0, math.log10(max(total_points, 1)) - 3)  # ~1 at 10k, ~4.1 at 13M

        if total_points < 10_000:
            self.min_zoom_simplified = 0
            self.max_zoom_simplified = 0
            self.simplification_multiplier = 0.0
            self.agg_bin_length_multiplier = 0.0
        else:
            self.min_zoom_simplified = 0
            self.max_zoom_simplified = min(14, 8 + int(point_scale))

        if self.is_point_like:
            self.min_zoom_simplified = 0
            self.max_zoom_simplified = min(14, 8 + int(point_scale))
            self.simplification_multiplier = 0.5 * point_scale * extent_scale
            self.agg_bin_length_multiplier = 1.0 * point_scale * extent_scale
        else:
            self.min_zoom_simplified = 2
            self.max_zoom_simplified = min(8, 4 + int(point_scale))
            self.simplification_multiplier = 2.0 * point_scale * extent_scale
            self.agg_bin_length_multiplier = 0.5 * point_scale * extent_scale

    def _generate_simplified_tables(self):

        non_geom_col_agg_query = ""
        optional_time_col_group_by_suffix = ""

        table_columns = self.con.sql(f"""
            SELECT column_name, data_type
            FROM information_schema.columns
            WHERE table_name = '{self.name}'
            ORDER BY ordinal_position;""").pl()

        for row in table_columns.iter_rows(named=True):
            col = row["column_name"]
            data_type = row["data_type"]

            if col not in ["geom", "area", "n_geoms_aggregated", "centroid", "geom_type"]:
                if data_type in DUCKDB_NUMERIC_TYPES:
                    distinct_vals = self.con.sql(
                        f"SELECT DISTINCT {col} FROM {self.name} WHERE {col} IS NOT NULL ORDER BY {col}"
                    ).pl()[col]

                    if len(distinct_vals) <= 10:
                        non_geom_col_agg_query += f"MODE({col}) AS {col}, "
                    else:
                        non_geom_col_agg_query += f"MEAN({col}) AS {col}, " 
                    non_geom_col_agg_query += f"SUM({col}) AS {col}_sum_aggr, " 
                elif data_type in DUCKDB_TIMESTAMP_TYPES:
                    non_geom_col_agg_query += f"{col}, "
                    optional_time_col_group_by_suffix += f", {col}"
                else:
                    non_geom_col_agg_query += f"MODE({col}) AS {col}, "

        if self.max_zoom_simplified == 0:
            zooms_to_simplify = []
        else:
            zooms_to_simplify = [
                ZOOM_SIMPLIFICATION_STEP * i
                for i in range(
                    self.min_zoom_simplified // ZOOM_SIMPLIFICATION_STEP,
                    (self.max_zoom_simplified // ZOOM_SIMPLIFICATION_STEP) + 1,
                )
            ]

        # Choose aggregation CTE based on geometry type
        if self.is_point_like:
            aggregated_cte = f"""
                aggregated AS (
                    SELECT 
                        {non_geom_col_agg_query}
                        ST_Point(AVG(ST_X(geom)), AVG(ST_Y(geom))) AS geom,
                        COUNT(*) AS n_geoms_aggregated
                    FROM min_lat_lons
                    GROUP BY lat_bin, lon_bin{{optional_time_col_group_by_suffix}}
                )"""
        else:
            aggregated_cte = f"""
                aggregated AS (
                    SELECT 
                        {non_geom_col_agg_query}
                        ST_Union_Agg(geom) AS geom,
                        COUNT(*) AS n_geoms_aggregated
                    FROM min_lat_lons
                    GROUP BY lat_bin, lon_bin{{optional_time_col_group_by_suffix}}
                )"""

        print(zooms_to_simplify)
        for i in reversed(range(len(zooms_to_simplify))):

            zoom = zooms_to_simplify[i]
            print(f"{zoom} --------------------")

            if (i + 1) < len(zooms_to_simplify):
                table_to_simplify = f"zooms.{self.name}_{zooms_to_simplify[i + 1]}"
            else:
                table_to_simplify = self.name

            tolerance = self.simplification_multiplier / (2**zoom)
            agg_bin_length = self.agg_bin_length_multiplier / (2**zoom)
            # bin_geom_keep_amount = max(int((4 * zoom) ** 2), 1)
            bin_geom_keep_amount = max(int(100 / (zoom + 1)), 1)

            print(f"tolerance = {tolerance}")
            print(f"agg_bin_length = {agg_bin_length}")
            print(f"bin_geom_keep_amount = {bin_geom_keep_amount}")

            # Format the aggregated CTE with the per-zoom optional suffix
            aggregated_cte_formatted = aggregated_cte.format(
                optional_time_col_group_by_suffix=optional_time_col_group_by_suffix
            )

            if self.is_point_like:
                simplified_geom_cte = f"""
                    simplified_geom_with_metrics AS (
                        SELECT
                            * EXCLUDE geom,
                            geom,
                            geom AS centroid,
                            0.0 AS area,
                            CAST(ST_GeometryType(geom) AS VARCHAR) AS geom_type
                        FROM aggregated
                    )"""
            else:
                simplified_geom_cte = f"""
                    simplified_geom_with_metrics AS (
                        SELECT 
                            * EXCLUDE geom, 
                            CASE 
                                WHEN CAST(ST_GeometryType(geom) AS VARCHAR) = 'MULTIPOINT' 
                                THEN ST_Centroid(geom)
                                WHEN CAST(ST_GeometryType(geom) AS VARCHAR) = 'MULTILINESTRING'
                                THEN ST_Simplify(
                                    (WITH parts AS (
                                        SELECT UNNEST(ST_Dump(geom), recursive := True)
                                    ),
                                    top_parts AS (
                                        SELECT geom FROM parts
                                        ORDER BY ST_Length(geom) DESC LIMIT {bin_geom_keep_amount}
                                    )
                                    SELECT ST_Union_Agg(geom) FROM top_parts),
                                    {tolerance}
                                )
                                WHEN CAST(ST_GeometryType(geom) AS VARCHAR) = 'MULTIPOLYGON'
                                THEN ST_Simplify(
                                    (WITH parts AS (
                                        SELECT UNNEST(ST_Dump(geom), recursive := True)
                                    ),
                                    top_parts AS (
                                        SELECT geom FROM parts
                                        ORDER BY ST_Area(geom) DESC LIMIT {bin_geom_keep_amount}
                                    )
                                    SELECT ST_Union_Agg(geom) FROM top_parts),
                                    {tolerance}
                                )
                                ELSE ST_Simplify(geom, {tolerance}) 
                            END AS geom,
                            ST_Centroid(geom) AS centroid,
                            ST_Area_Spheroid(geom) AS area, 
                            CAST(ST_GeometryType(geom) AS VARCHAR) AS geom_type
                        FROM aggregated         
                    )"""

            self.con.execute(f"""
                CREATE TABLE zooms.{self.name}_{zoom} AS (
                    WITH min_lat_lons AS (
                        SELECT 
                            * EXCLUDE (centroid, area, geom_type),
                            CAST(ST_X(ST_Centroid(geom)) / {agg_bin_length} AS INTEGER) AS lon_bin, 
                            CAST(ST_Y(ST_Centroid(geom)) / {agg_bin_length} AS INTEGER) AS lat_bin
                        FROM {table_to_simplify}
                        WHERE NOT ST_IsEmpty(geom)
                    ),
                    {aggregated_cte_formatted},
                    {simplified_geom_cte}
                    SELECT * FROM simplified_geom_with_metrics
                    WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                );""")

            self.con.execute(f"CREATE INDEX {self.name}_{zoom}_idx ON zooms.{self.name}_{zoom} USING RTREE (geom);")

    def table_to_fetch(self, zoom: int | float):
        if self.max_zoom_simplified == 0 or zoom > self.max_zoom_simplified:
            return self.name

        # Round down to nearest simplification step
        zoom_to_fetch = max(
            (int(zoom) // ZOOM_SIMPLIFICATION_STEP) * ZOOM_SIMPLIFICATION_STEP,
            self.min_zoom_simplified,
        )

        return f"zooms.{self.name}_{zoom_to_fetch}"

    # def create_geometry_variations(self, zoom):
    #     """
    #     Create extra geometry column for centroid. TODO: create hexagon geometry column
    #     """

    def get_data(self, zoom: int | float, bounds_wkt: str, filter_sql_string: str = "") -> DuckDBPyRelation:

        table_to_fetch = self.table_to_fetch(zoom)
        print(table_to_fetch)

        # TODO: only add filter if bounds_wkt is not None

        query = f"""--sql
            WITH filtered_geoms AS (
                SELECT 
                    * EXCLUDE (geom, centroid),
                    UNNEST(
                        ST_Dump(
                            ST_Intersection( 
                                geom,
                                ST_GeomFromText('{bounds_wkt}') 
                            )
                        ),
                        recursive := True
                    ) AS geom
                FROM {table_to_fetch}
                WHERE ST_Intersects(geom, ST_GeomFromText('{bounds_wkt}'))
                {filter_sql_string}
            )

            SELECT
                * EXCLUDE geom, 
                ST_AsText(geom) AS geom, 
                ST_AsText(ST_Centroid(geom)) AS centroid 
            FROM filtered_geoms
            """

        return self.con.sql(query)

    def set_geojson_data(self, data: DuckDBPyRelation):

        df = preprocess_for_json(data.df())  # TODO: try removing this

        self.data_geojson = gpd.GeoDataFrame(df[[c for c in df.columns if c != "centroid"]], geometry="geom")
        self.data_geojson.set_crs(epsg=4326, inplace=True)
        self.data_geojson = geopandas_to_geojson(self.data_geojson)

        self.data_centroid_geojson = gpd.GeoDataFrame(df[[c for c in df.columns if c != "geom"]], geometry="centroid")
        self.data_centroid_geojson.set_crs(epsg=4326, inplace=True)
        self.data_centroid_geojson = geopandas_to_geojson(self.data_centroid_geojson)

    def scan_columns(self):
        """
        Get information on columns (e.g. min and max value) which can be used by layers when coloring by value etc
        :param name: table name in the tile server to scan (optional)
        :type name: str
        :param df: A dataframe to scan instead of tile server table (optional)
        :type df: pl.DataFrame | pd.DataFrame
        """

        # table_columns = con.sql(
        #     f"""
        #     SELECT column_name, data_type
        #     FROM information_schema.columns
        #     WHERE table_name = '{name}'
        #     ORDER BY ordinal_position;"""
        # ).pl()

        table_columns = (
            self.con.sql(f"DESCRIBE {self.name}")
            .pl()[["column_name", "column_type"]]
            .rename({"column_type": "data_type"})
        )

        print(table_columns)

        for row in table_columns.iter_rows(named=True):
            col = row["column_name"]
            self.columns[col] = {}
            if row["data_type"] == "VARCHAR":
                self.columns[col]["data_type"] = row["data_type"]
                distinct_vals = self.con.sql(
                    f"SELECT DISTINCT {col} FROM {self.name} WHERE {col} IS NOT NULL ORDER BY {col}"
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
                    self.con.sql(
                        f"SELECT MIN({col}) AS {col} FROM {self.name} WHERE (NOT isnan({col})) AND ({col} IS NOT NULL)"
                    )
                    .pl()[col]
                    .item(0)
                )

                min_value_most_agged = (
                    self.con.sql(
                        f"SELECT MIN({col}) AS {col} FROM zooms.{self.name}_{self.min_zoom_simplified} WHERE (NOT isnan({col})) AND ({col} IS NOT NULL)"
                    )
                    .pl()[col]
                    .item(0)
                )
                min_value = min(min_value, min_value_most_agged)
                self.columns[col]["min"] = min_value

                max_value = (
                    self.con.sql(
                        f"SELECT MAX({col}) AS {col} FROM {self.name} WHERE (NOT isnan({col})) AND ({col} IS NOT NULL)"
                    )
                    .pl()[col]
                    .item(0)
                )

                max_value_most_agged = (
                    self.con.sql(
                        f"SELECT MAX({col}) AS {col} FROM zooms.{self.name}_{self.min_zoom_simplified} WHERE (NOT isnan({col})) AND ({col} IS NOT NULL)"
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
                                self.columns[col]["histogram"] = self.con.sql(f"""--sql
                                    WITH with_bins AS (
                                        SELECT
                                            FLOOR({bin_size} * ({col} - {min_value}) / ({dist})) AS bin,
                                            ((FLOOR({bin_size} * ({col} - {min_value}) / ({dist})) / {bin_size}) * {dist}) + {min_value} AS {col}
                                        FROM {self.name}     
                                    )
                                                                                                                
                                    SELECT FIRST({col}) AS {col}, COUNT(*) AS count FROM with_bins GROUP BY bin ORDER BY {col}
                                    """).pl()

                            self.columns[col]["normalize_mapping"] = lambda x: (x - min_value) / (max_value - min_value)
                            self.columns[col]["default_filter_type"] = "range"

                    # TODO:
                    # if row['data_type'] in DUCKDB_TIMESTAMP_TYPES:
                    #     ...

        # info on geometry types
        distinct_vals_df = self.con.execute(
            f"SELECT geom_type, COUNT(*) AS cnt FROM {self.name} GROUP BY geom_type"
        ).pl()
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
