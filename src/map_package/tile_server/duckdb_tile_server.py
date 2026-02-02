import mapbox_vector_tile as mvt
import duckdb
from duckdb import DuckDBPyConnection
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import uvicorn
import threading
import nest_asyncio
import polars as pl
import asyncio
from tile_server.utils import preprocess_df, fetch_mvt_as_geojson, temp_dump_geojson, delete_temp_geojson
from config import DUCKDB_NUMERIC_TYPES, DUCKDB_TIMESTAMP_TYPES

MVT_EXTENT = 4096
WEB_MERCATOR_EXTENT = 20037508.342789244
MAX_ZOOM_SIMPLIFIED = 12  # from this zoom onwards we just show the full resolution data
MIN_ZOOM_SIMPLIFIED = 2
ZOOM_SIMPLIFICATION_STEP = 2  # from zoom MAX_ZOOM_SIMPLIFIED -> generate incremental simplifications in steps


class DuckDBTileServer:

    def __init__(self):

        self.min_zoom_simplified = MIN_ZOOM_SIMPLIFIED
        self.max_zoom_simplified = MAX_ZOOM_SIMPLIFIED
        self.zooms_to_simplify = [
            ZOOM_SIMPLIFICATION_STEP * i
            for i in range(
                MIN_ZOOM_SIMPLIFIED // ZOOM_SIMPLIFICATION_STEP, (MAX_ZOOM_SIMPLIFIED // ZOOM_SIMPLIFICATION_STEP) + 1
            )
        ]

        self.vector_tile_sources = {}  # <- config for where an actual vector tile url used for the input data

        nest_asyncio.apply()

        self.port = 8000
        self.app = FastAPI(title="DuckDB Tile Server")
        self.app.add_middleware(
            CORSMiddleware,
            allow_origins=["*"],
            allow_methods=["*"],
            allow_headers=["*"],
        )
        self.thread = None

        self.setup_db()
        self._register_routes()
        self.start_tile_server()

    def setup_db(self):

        con: DuckDBPyConnection = duckdb.connect("tiles")
        con.execute("INSTALL spatial; LOAD spatial; SET arrow_large_buffer_size=true;")

        tables = con.execute("SHOW TABLES").fetchall()
        for (t,) in tables:
            con.execute(f"DROP TABLE {t}")

        con.execute("CREATE SCHEMA IF NOT EXISTS zooms;")
        zoom_tables = con.execute("SHOW TABLES FROM zooms").fetchall()
        for (t,) in zoom_tables:
            con.execute(f"DROP TABLE zooms.{t}")

    def connect(self):
        con = duckdb.connect("tiles")
        con.execute("LOAD spatial;")
        return con

    def start_tile_server(self):
        """Start the FastAPI server in a background thread."""
        if self.thread and self.thread.is_alive():
            print("Server already running.")
            return

        def run():
            uvicorn.run(self.app, host="127.0.0.1", port=self.port, log_level="info", access_log=False)

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()
        print(f"✅ Server running at http://127.0.0.1:{self.port}")

    def table_to_fetch(self, name: str, z: int):
        max_zoom_to_use_simplified = min(MAX_ZOOM_SIMPLIFIED + ZOOM_SIMPLIFICATION_STEP, 20)

        zoom_to_fetch = max(
            min(int(((z // ZOOM_SIMPLIFICATION_STEP) + 1) * ZOOM_SIMPLIFICATION_STEP), max_zoom_to_use_simplified),
            MIN_ZOOM_SIMPLIFIED,
        )
        table_to_fetch = name if zoom_to_fetch >= max_zoom_to_use_simplified else f"zooms.{name}_{zoom_to_fetch}"
        return table_to_fetch

    def fetch_tile(self, name: str, z: int, x: int, y: int, fetch_centroid=False):

        table_to_fetch = self.table_to_fetch(name, z)

        n = 2**z
        tile_length = (2 * WEB_MERCATOR_EXTENT) / n
        min_x = -WEB_MERCATOR_EXTENT + x * tile_length
        min_y = WEB_MERCATOR_EXTENT - (y + 1) * tile_length

        geom_col = "centroid" if fetch_centroid else "geom"
        geom_type = "'POINT' AS geom_type" if fetch_centroid else "geom_type"

        query = f"""--sql
            WITH filtered_geom_3857 AS (
                SELECT 
                    * EXCLUDE (geom, centroid, geom_type),
                    {geom_type},
                    UNNEST(
                        ST_Dump(
                            ST_Transform(
                                ST_FlipCoordinates(
                                ST_Intersection( 
                                    {geom_col},
                                    ST_Transform((ST_TileEnvelope({z}, {x}, {y})), 'EPSG:3857', 'EPSG:4326', always_xy:=True) 
                                )),
                                'EPSG:4326', 
                                'EPSG:3857'
                            )
                        ),
                        recursive := True
                    ) AS geom
                FROM {table_to_fetch}
                WHERE ST_Intersects(geom, ST_Transform((ST_TileEnvelope({z}, {x}, {y})), 'EPSG:3857', 'EPSG:4326', always_xy:=True))
            )

            SELECT 
                * EXCLUDE geom,
                ST_AsText(
                    ST_MakeValid(
                        ST_Scale(
                            ST_Translate(
                                geom, 
                                {-min_x},
                                {-min_y}
                            ),
                            {MVT_EXTENT / tile_length},
                            {MVT_EXTENT / tile_length}
                        )                        
                    )
                ) AS geom
            FROM filtered_geom_3857
            """

        with self.connect() as con:
            df = con.sql(query).pl()

        mvt_data = mvt.encode(
            [
                {
                    "name": name,
                    "features": [
                        {
                            "geometry": row["geom"],
                            "properties": {col: row[col] for col in df.columns if col != "geom"},
                        }
                        for row in df.iter_rows(named=True)
                    ],
                }
            ]
        )
        return Response(content=mvt_data, media_type="application/x-protobuf")

    def _register_routes(self):

        @self.app.get("/tiles/{name}/{z}/{x}/{y}.mvt")
        async def tiles(name: str, z: int, x: int, y: int):
            return await asyncio.to_thread(self.fetch_tile, name, z, x, y, False)

        @self.app.get("/tiles/centroids/{name}/{z}/{x}/{y}.mvt")
        async def centroid_tiles(name: str, z: int, x: int, y: int):
            return await asyncio.to_thread(self.fetch_tile, name, z, x, y, True)
        
        @self.app.get("/relay_tiles/{name}/{z}/{x}/{y}.mvt")
        async def relay_tiles(name: str, z: int, x: int, y: int):
            return await asyncio.to_thread(self.relay_tile, name, z, x, y)

        @self.app.get("/tiles/{name}/metadata.json")
        def metadata(name: str):
            """
            TODO
            """
            return JSONResponse({"name": name, "description": ""})

    def add_data(self, name: str, df: pl.DataFrame):

        print("preprocessing dataframe")
        df = preprocess_df(df)

        with self.connect() as con:

            con.execute(
                f"""
                CREATE TABLE {name} AS (
                    WITH geom_table AS (
                        SELECT
                            * EXCLUDE geom, 
                            ST_GeomFromText(geom) AS geom
                        FROM df
                    )
                    SELECT
                        *, 
                        ST_Centroid(geom) AS centroid, 
                        ST_Area_Spheroid(geom) AS area,
                        1 AS n_geoms_aggregated,
                        CAST(ST_GeometryType(geom) AS VARCHAR) AS geom_type
                    FROM geom_table
                );"""
            )
            con.execute(f"CREATE INDEX {name}_idx ON {name} USING RTREE (geom);")

            non_geom_col_agg_query = ""
            optional_time_col_group_by_suffix = ""

            table_columns = con.sql(
                f"""
                SELECT column_name, data_type
                FROM information_schema.columns
                WHERE table_name = '{name}'
                ORDER BY ordinal_position;"""
            ).pl()

            for row in table_columns.iter_rows(named=True):
                col = row["column_name"]
                data_type = row["data_type"]

                if col not in ["geom", "area", "n_geoms_aggregated", "centroid", "geom_type"]:
                    if data_type in DUCKDB_NUMERIC_TYPES:
                        distinct_vals = con.sql(
                            f"SELECT DISTINCT {col} FROM {name} WHERE {col} IS NOT NULL ORDER BY {col}"
                        ).pl()[col]

                        # TODO: be a bit more clever here
                        if len(distinct_vals) <= 10:
                            non_geom_col_agg_query += f"MODE({col}) AS {col}, "
                        else:
                            non_geom_col_agg_query += f"MEAN({col}) AS {col}, "
                    elif data_type in DUCKDB_TIMESTAMP_TYPES:
                        non_geom_col_agg_query += f"{col}, "
                        optional_time_col_group_by_suffix += f", {col}"
                    else:
                        non_geom_col_agg_query += f"MODE({col}) AS {col}, "

            for i in reversed(range(len(self.zooms_to_simplify))):

                zoom = self.zooms_to_simplify[i]

                if (i + 1) < len(self.zooms_to_simplify):
                    table_to_simplify = f"zooms.{name}_{self.zooms_to_simplify[i + 1]}"
                else:
                    table_to_simplify = name

                tolerance = 0.5 / (2 ** (zoom)) 

                agg_bin_length = 2 / (2 ** max(0, zoom - 1))

                con.execute(
                    f"""
                    CREATE TABLE zooms.{name}_{zoom} AS (
                        WITH min_lat_lons AS (
                            SELECT 
                                * EXCLUDE (centroid, area, geom_type), 
                                CAST(ST_XMin(geom) / {agg_bin_length} AS INTEGER) AS min_lon_bin, 
                                CAST(ST_YMin(geom) / {agg_bin_length} AS INTEGER) AS min_lat_bin 
                            FROM {table_to_simplify}
                        ),

                        aggregated AS (
                            SELECT 
                                {non_geom_col_agg_query}
                                ST_Union_Agg(geom) AS geom,
                                COUNT(*) AS n_geoms_aggregated
                            FROM min_lat_lons
                            GROUP BY min_lat_bin, min_lon_bin{optional_time_col_group_by_suffix}
                        ), 
                     
                        simplified_geom_with_metrics AS (
                            SELECT 
                                * EXCLUDE geom, 
                                CASE 
                                    WHEN CAST(ST_GeometryType(geom) AS VARCHAR) = 'MULTIPOINT' 
                                    THEN ST_Centroid(geom)
                                    ELSE ST_Simplify(geom, {tolerance}) 
                                END AS geom,
                                ST_Centroid(geom) AS centroid,
                                ST_Area_Spheroid(geom) AS area, 
                                CAST(ST_GeometryType(geom) AS VARCHAR) AS geom_type
                            FROM aggregated         
                        )

                        SELECT * FROM simplified_geom_with_metrics
                        WHERE NOT ST_IsEmpty(geom)                        
                );"""
                )

                con.execute(f"CREATE INDEX {name}_{zoom}_idx ON zooms.{name}_{zoom} USING RTREE (geom);")

    def update_table_with_geojson(self, geojson_dict: dict, name, z, x, y):
        
        temp_dump_geojson(geojson_dict, name, z, x, y)

        with self.connect() as con: 
            con.sql(f"""
                INSERT INTO {name} 
                SELECT * FROM ST_Read('tmp/{name}/{z}_{x}_{y}.geojson');

                DELETE FROM {name}
                WHERE NOT ... -- TODO: how to do this???
            """)

        delete_temp_geojson(name, z, x, y)

    def add_vector_tileset(self, name: str, url: str, query_params: str): 

        self.vector_tile_sources[name] = {'url' : url, 'query_params': query_params}

        # populate with some initial data
        for x in range(4):
            for y in range(4):
                geojson_dict = fetch_mvt_as_geojson(url, 2, x, y, query_params)
                self.update_table_with_geojson(geojson_dict, name, 2, x, y)

    def relay_tile(self, name: str, z: int, x: int, y: int):

        if name not in self.vector_tile_sources:
            raise ValueError(f"{name} not added as a vector tile source to be relayed...")
        
        geojson_dict, mvt_data = fetch_mvt_as_geojson(
            self.vector_tile_sources[name].url, 
            2, 
            x, 
            y, 
            self.vector_tile_sources[name].query_params
        )

        self.update_table_with_geojson(geojson_dict, name, z, x, y)

        # just return the raw vector tile data we fetched from the URL
        return Response(content=mvt_data, media_type="application/x-protobuf")
