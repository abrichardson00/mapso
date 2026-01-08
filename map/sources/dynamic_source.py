import polars as pl
import pandas as pd
import geopandas as gpd
import duckdb
from datetime import datetime
from maplibre.sources import GeoJSONSource
from maplibre.utils import geopandas_to_geojson
from map.sources.source import Source
from duckdb_tile_server.duckdb_tile_server import DuckDBTileServer
from config import DUCKDB_NUMERIC_TYPES, DUCKDB_TIMESTAMP_TYPES


def preprocess_df(data: pd.DataFrame):
    c = data.columns
    if 'geom' not in c:
        if ('longitude' in c and 'latitude' in c) or ('lon' in c and 'lat' in c) or ('long' in c and 'lat' in c):
            data["geom"] = gpd.points_from_xy(data["longitude"], data["latitude"])


def preprocess_for_json(data: pd.DataFrame):
    """We turn data into GeoJSON sources - but timestamp or ndarray type cant be in JSON :("""

    datetime_cols = data.select_dtypes(include=["datetime64[ns]", "datetime64[ns, UTC]"])
    for col in datetime_cols:
        data[col] = data[col].apply(lambda x: datetime.strftime(x, format="%Y-%m-%d"))

    object_cols = data.select_dtypes(include=["object"]).columns.tolist()
    for col in object_cols:
        if col != "geom":
            data[col] = data[col].apply(lambda x: str(x))

    return data

def to_geojson_dict(data: pd.DataFrame):
    data = preprocess_for_json(data.copy())
    data_gpd = gpd.GeoDataFrame(data, geometry="geom")
    data_gpd.set_crs(epsg=4326, inplace=True)
    return geopandas_to_geojson(data_gpd)


class DynamicSource(Source):

    def __init__(self, df: pl.DataFrame | pd.DataFrame, name: str):
        super().__init__(name)

        self.maplibre_source = GeoJSONSource({})
        self.maplibre_centroid_source = GeoJSONSource({})

    def set_data(self, df: pl.DataFrame | pd.DataFrame):

        # if isinstance(df, pl.DataFrame):
        #     df = pd.DataFrame(df)

        con = duckdb.connect()
        columns = con.sql(
            """
            SELECT column_name, data_type
            FROM information_schema.columns
            WHERE table_name = df
            ORDER BY ordinal_position;"""
        ).pl()

        self.data = df
            
        geojson = to_geojson_dict(df)

        self.m.set_
