"""DataSourcesMixin: data methods for Map (see map.py). Mixed into Map; relies on the
shared instance state set up in Map.__init__."""

import time

import polars as pl
from typing import Literal
from duckdb import DuckDBPyRelation
from mapso.map.sources import ParquetSource, GeoParquetSource, DynamicDataFrameSource
from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT
from mapso.logs import LOGGER

# storage backends selectable via add_data(storage=...); the default is GeoParquet
# (compact WKB tiles, interoperable), with 'parquet' the GeoJSON-text fallback.
_SOURCE_BACKENDS = {"geoparquet": GeoParquetSource, "parquet": ParquetSource}
_DEFAULT_BACKEND = "geoparquet"


class DataSourcesMixin:

    def add_data(
        self,
        name: str,
        df: pl.DataFrame,
        selected_by: Literal["bounds", "polygon"] | list[Literal["bounds", "polygon"]] = None,
        storage: str = "auto",
        persist_parquet_files: bool = False,
        dimensions: list[str] = None,
        dimension_max_cardinality: int = 50,
        parse_dates: dict = None,
        simplification=None,
    ):
        """
        Add a dataframe as a data source that can be queried and rendered on the map.

        :param name: A name for the data so that layers/filters etc to refer to it
        :type name: str
        :param df: The input data, a polars dataframe
        :type df: pl.DataFrame
        :param selected_by: Whether to query the dataset from the map using the bounds or drawn polygon selection.
        :type selected_by: Literal['bounds', 'polygon'] | list[Literal['bounds', 'polygon']]
        :param storage: The tile backend: 'geoparquet' (default; compact WKB tiles,
            interoperable) or 'parquet' (GeoJSON-text tiles). Any other value uses the
            default.
        :type storage: str
        :param persist_parquet_files: When True the parquet tiles are written to
            ./temp/{name}/ (persisted, inspectable) instead of a throwaway temp dir.
        :type persist_parquet_files: bool
        :param dimensions: explicit list of dimension columns (the GROUP BY keys that make
            aggregated-view filtering exact); if omitted they are auto-detected by
            cardinality.
        :type dimensions: list[str]
        :param dimension_max_cardinality: a column with at most this many distinct values is
            auto-classified as a dimension (rather than a measure/passthrough).
        :type dimension_max_cardinality: int
        :param parse_dates: {column: strptime format} for date/time string columns whose
            format can't be safely auto-detected, e.g. {'when': '%d/%m/%Y'}. ISO-8601
            strings are detected automatically and don't need this.
        :type parse_dates: dict
        :param simplification: a SimplificationPolicy deciding how much to simplify per
            zoom (see mapso.map.simplification). Defaults to DensityPolicy, whose
            aggressiveness scales continuously with the dataset's spatial density.
        :type simplification: SimplificationPolicy
        """
        t_start = time.perf_counter()

        backend = _SOURCE_BACKENDS.get(storage, _SOURCE_BACKENDS[_DEFAULT_BACKEND])
        self.sources[name] = backend(
            name,
            self.duckdb_con,
            df,
            dimensions=dimensions,
            dimension_max_cardinality=dimension_max_cardinality,
            persist_parquet_files=persist_parquet_files,
            parse_dates=parse_dates,
            simplification=simplification,
        )

        self.source_polars_schemas[name] = df.schema

        if selected_by is not None:

            if isinstance(selected_by, str):
                if selected_by == "polygon":
                    selected_by = ["polygon"]
                elif selected_by == "bounds":
                    selected_by = ["bounds"]
                else:
                    raise ValueError(f"Provided selected_by: '{selected_by}' is not valid.")

            if "polygon" in selected_by:
                self.polygon_selectable_sources.append(name)
                self.data_in_drawn_polygons[name] = {}
            if "bounds" in selected_by:
                self.bound_selectable_sources.append(name)
                # start with an empty relation carrying the real get_data schema, so
                # get_data_in_bounds always returns a (lazy) DuckDBPyRelation - the same
                # type the view/filter refetch paths produce - rather than a polars frame.
                t = time.perf_counter()
                self.data_in_bounds[name] = self.sources[name].get_data(0, GLOBAL_MAP_BOUNDS_WKT).limit(0)
                LOGGER.info("add_data %r: bounds selection init %.3fs", name,
                            time.perf_counter() - t)
            if ("bounds" not in selected_by) and ("polygon" not in selected_by):
                raise ValueError(f"Provided selected_by: '{selected_by}' is not valid.")

        if name not in self.layers:
            self.layers[name] = {}

        if name not in self.filters:
            self.filters[name] = {}

        # render state: the source's initial GeoJSONSource holds the whole-world
        # (coarsest-tile) dataset, built with no filters active
        self.world_layer_active[name] = True
        self.world_filter_sig[name] = self._source_filter_signature(name)
        self.render_state.pop(name, None)

        LOGGER.info("add_data %r: %.3fs total (incl. source build)", name,
                    time.perf_counter() - t_start)

    def add_dynamic_data(self, name: str):
        """
        Create a 'dynamic' data source, who's data can be repeatedly updated via set_data(name, data).
        If plotting a large dataset, you should create a static data source instead with add_data()

        :param name: name of the dynamic data source
        :type name: str
        """
        self.sources[name] = DynamicDataFrameSource(name)
        self.source_polars_schemas[name] = {}
        if name not in self.layers:
            self.layers[name] = {}
        if name not in self.filters:
            self.filters[name] = {}

    def set_data(self, name: str, df: pl.DataFrame):
        """
        Set the data for a dynamic data source

        :param name: name of dynamic data source
        :type name: str
        :param df: The data to set the source to
        :type df: pl.DataFrame
        """

        if name not in self.sources:
            raise ValueError(f"{name} not in self.sources...")
        if not isinstance(self.sources[name], DynamicDataFrameSource):
            raise ValueError(f"{name} is not a dynamic source. You can't set its data.")

        source: DynamicDataFrameSource = self.sources[name]
        source.set_data(df)
        self.source_polars_schemas[name] = df.schema

        for layer_name, layer in self.layers[name].items():

            if layer.use_centroid:
                self.m.set_data(layer_name, source.data_centroid_geojson)
            else:
                self.m.set_data(layer_name, source.data_geojson)

            for property in layer.properties:
                self._update_layer_property(name, layer_name, property)

    def update_layer_data(self, name, data: DuckDBPyRelation):
        if name not in self.sources:
            raise ValueError(f"{name} not in self.sources...")
        if not isinstance(self.sources[name], ParquetSource):
            raise ValueError(f"{name} is not a dynamic source. You can't set its data.")

        source: ParquetSource = self.sources[name]
        frame = data.pl()
        source.set_geojson_frame(frame)
        self.source_polars_schemas[name] = frame.schema  # TODO: I hate this, fix

        for layer_name, layer in self.layers[name].items():
            if layer.use_centroid:
                self.m.set_data(layer_name, source.data_centroid_geojson)
            else:
                self.m.set_data(layer_name, source.data_geojson)

            for property in layer.properties:
                self._update_layer_property(name, layer_name, property)

    def push_world_cache(self, name):
        """
        Push the source's cached whole-world GeoJSON (snapshotted at add_data time, refreshed
        when filters change in the world regime - see refresh_world_cache) to its layers. No
        query, no re-assembly: the coarsest-tile dataset is zoom-independent, so the cached
        dict can be re-pushed verbatim when the map returns to whole-world view.
        """
        source = self.sources[name]
        self.source_polars_schemas[name] = source.world_schema
        for layer_name, layer in self.layers[name].items():
            if layer.use_centroid:
                self.m.set_data(layer_name, source.world_centroid_geojson)
            else:
                self.m.set_data(layer_name, source.world_geojson)

            for property in layer.properties:
                self._update_layer_property(name, layer_name, property)

    def refresh_world_cache(self, name):
        """
        Snapshot the source's current (just-pushed) GeoJSON as the whole-world cache, stamped
        with the active server-side filter signature. Call after update_layer_data in the
        world regime, so a later crossing back to whole-world view can re-push without
        re-querying as long as the filters are unchanged.
        """
        source = self.sources[name]
        source.world_geojson = source.data_geojson
        source.world_centroid_geojson = source.data_centroid_geojson
        source.world_schema = self.source_polars_schemas[name]
        self.world_filter_sig[name] = self._source_filter_signature(name)
