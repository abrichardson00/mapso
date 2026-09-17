from mapso.map.sources.dataframe_source import DataFrameSource


class DynamicDataFrameSource(DataFrameSource):
    """
    A map data source whose data can be updated via its set_data() method
    """

    def set_data(self, data, geometry=None, crs=None):
        """Replace the data. `data` is anything add_data accepts (a frame, a file, a
        query...); `geometry` / `crs` as for add_data."""
        self._set_data(data, geometry=geometry, crs=crs)
