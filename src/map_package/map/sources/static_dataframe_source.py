import pandas as pd
import polars as pl
from maplibre.sources import GeoJSONSource
from maplibre.utils import geopandas_to_geojson
from map.sources.dataframe_source import DataFrameSource, to_geojson_dict


class StaticDataFrameSource(DataFrameSource):
    """
    A map data source t
    """

    def __init__(self, name: str, df: pl.DataFrame | pd.DataFrame):
        super().__init__(name)

        self.run_scan(name, df)


        self.maplibre_source = GeoJSONSource(data=to_geojson_dict()
        )

        self.maplibre_centroid_source = GeoJSONSource(
        )

