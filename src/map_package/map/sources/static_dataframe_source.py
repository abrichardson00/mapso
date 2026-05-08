import pandas as pd
import polars as pl
from maplibre.sources import GeoJSONSource
from map.sources.dataframe_source import DataFrameSource


class StaticDataFrameSource(DataFrameSource):
    """
    A map data source that ...
    """

    def __init__(self, name: str, df: pl.DataFrame | pd.DataFrame):
        super().__init__(name)
        self._set_data(df)
        self.maplibre_source = GeoJSONSource(data=self.data_geojson)
        self.maplibre_centroid_source = GeoJSONSource(data=self.data_centroid_geojson)
