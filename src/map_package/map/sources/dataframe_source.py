import polars as pl
import pandas as pd
import geopandas as gpd
import duckdb
from duckdb import DuckDBPyConnection
from datetime import datetime
from maplibre.sources import GeoJSONSource
from maplibre.utils import geopandas_to_geojson
from shapely import wkt
from map.sources.source import Source
from tile_server.duckdb_tile_server import preprocess_df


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


def to_geojson_dict(data: pd.DataFrame, geom_col: str = 'geom'):
    data = preprocess_for_json(data.copy())
    data_gpd = gpd.GeoDataFrame(data, geometry="geom")
    data_gpd.set_crs(epsg=4326, inplace=True)
    return data_gpd


class DataFrameSource(Source):
    """
    A map data source whose data can be updated via its set_data() method
    """

    def __init__(self, name: str):
        super().__init__(name)

        self.maplibre_source = GeoJSONSource(data={})
        self.maplibre_centroid_source = GeoJSONSource(data={})

        self.maplibre_source_layer_name = None


    def _set_data(self, df: pl.DataFrame | pd.DataFrame):
        """
        Any geojson source can have the data set by a dataframe. But only DynamicDataFrameSource has this
        used externally. 
        """

        if 'geom' not in df.columns: 
            raise ValueError('Input dataframe must have a geom column')

        if len(df) == 0: 
            df = pl.DataFrame({'geom' : ['POLYGON EMPTY']})
        elif (len(df) == 1) and (df['geom'][0] is None):
            df = pl.DataFrame(df)
            df = df.with_columns([pl.lit('POLYGON EMPTY').alias('geom')])

        df = preprocess_df(df)

        con: DuckDBPyConnection = duckdb.connect()
        con.execute("INSTALL spatial; LOAD spatial; SET arrow_large_buffer_size=true;")
        
        self.data = con.sql(f"""
            SELECT 
                *, 
                ST_AsText(ST_Centroid(ST_GeomFromText(geom))) AS centroid,
                1 AS n_geoms_aggregated,
                ST_Area_Spheroid(ST_GeomFromText(geom)) AS area, 
                CAST(ST_GeometryType(ST_GeomFromText(geom)) AS VARCHAR) AS geom_type
            FROM df      
            -- maybe need to filter for not empty geom???????????????
        """).to_df()

        print(f"Running run_scan")
        self.run_scan(df=self.data)

        df_for_json = preprocess_for_json(self.data)  # TODO: try removing this

        self.data_geojson = gpd.GeoDataFrame(df_for_json[[c for c in df_for_json.columns if c != 'centroid']], geometry="geom")
        self.data_geojson.set_crs(epsg=4326, inplace=True)
        self.data_geojson = geopandas_to_geojson(self.data_geojson)

        self.data_centroid_geojson = gpd.GeoDataFrame(df_for_json[[c for c in df_for_json.columns if c != 'geom']], geometry="centroid")
        self.data_centroid_geojson.set_crs(epsg=4326, inplace=True)
        self.data_centroid_geojson = geopandas_to_geojson(self.data_centroid_geojson)
