import polars as pl
import pandas as pd
from maplibre.sources import GeoJSONSource as GeoJSONSource
from map.sources.dataframe_source import DataFrameSource

class DynamicDataFrameSource(DataFrameSource):
    """
    A map data source whose data can be updated via its set_data() method
    """

    def __init__(self, name: str):
        super().__init__(name)

    def set_data(self, df: pl.DataFrame | pd.DataFrame):
        self._set_data(df)