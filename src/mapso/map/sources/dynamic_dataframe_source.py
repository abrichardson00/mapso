from mapso.map.sources.dataframe_source import DataFrameSource


class DynamicDataFrameSource(DataFrameSource):
    """A map data source whose data is replaced with set_data()."""

    def set_data(self, data, geometry=None, crs=None):
        """Replace the data with anything add_data accepts; `geometry`/`crs` as for add_data."""
        self._set_data(data, geometry=geometry, crs=crs)
