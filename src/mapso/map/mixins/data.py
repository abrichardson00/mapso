"""DataSourcesMixin: data methods for Map (see map.py). Mixed into Map; relies on the
shared instance state set up in Map.__init__."""

import time

import polars as pl
from typing import Literal
from duckdb import DuckDBPyRelation
from mapso.map.sources import ParquetSource, GeoParquetSource, DynamicDataFrameSource
from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT
from mapso.config import MAX_INPUT_VERTICES
from mapso.map.partitions import suggest_partition_columns
from mapso.map.helpers import estimate_non_point_vertices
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
        selected_by: Literal["bounds", "polygon", "click"] | list[Literal["bounds", "polygon", "click"]] = None,
        storage: str = "auto",
        persist_parquet_files: bool = False,
        dimensions: list[str] = None,
        dimension_max_cardinality: int = 50,
        parse_dates: dict = None,
        simplification=None,
        partitions: list[str] = None,
        max_input_gb: float = 2.0,
        max_input_vertices: int = MAX_INPUT_VERTICES,
        override_big_data_warning: bool = False,
    ):
        """
        Add a dataframe as a data source that can be queried and rendered on the map.

        :param name: A name for the data so that layers/filters etc to refer to it
        :type name: str
        :param df: The input data, a polars dataframe
        :type df: pl.DataFrame
        :param selected_by: How the dataset can be queried back from the map: 'bounds'
            (the visible area), 'polygon' (drawn polygons) and/or 'click' (the feature at
            the last click point, via get_clicked_data).
        :type selected_by: Literal['bounds', 'polygon', 'click'] | list[Literal['bounds', 'polygon', 'click']]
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
            zoom (see mapso.simplification). Defaults to DensityPolicy, whose
            aggressiveness scales continuously with the dataset's spatial density.
        :type simplification: SimplificationPolicy
        :param partitions: optional list of low-cardinality column names to partition the
            build on. The data is filtered to one partition at a time, each is run through
            the simplification pipeline separately, and written to its own
            {col}={value} directory (hive layout: {parquet dir}/{name}/{col}={value}/
            full.parquet, z4.parquet, ...). This bounds the build's peak memory to the
            largest partition
            instead of the whole dataset, and reads prune to the directories matching an
            active filter on a partition column. Partition columns must be null-free, have
            at most `dimension_max_cardinality` distinct values, and hold path-safe values;
            they are added to the source's dimensions (filterable, exact on aggregated
            views).
        :type partitions: list[str]
        :param max_input_gb: big-input guard - if the estimated input size exceeds this
            many GB, add_data raises instead of building (the build materializes the data
            into an in-memory DuckDB table plus a per-zoom cascade, which can exhaust
            available memory). With `partitions`, the LARGEST partition is what's
            measured. None disables the guard.
        :type max_input_gb: float
        :param max_input_vertices: big-input guard - if the estimated total number of
            line/polygon vertices in the `geom` column exceeds this, add_data raises.
            Vertex count (unlike row/byte count) is what drives the size of the GeoJSON
            pushed to the browser: the whole dataset is rendered at coarsest zoom on load,
            and dense line/polygon data can produce tens of MB of JSON from a small
            dataframe. POINT rows don't count (point renders are bounded regardless of
            row count). Measured over the WHOLE input, not per partition - partitioning
            bounds build memory, not the rendered payload. None disables the guard.
        :type max_input_vertices: int
        :param override_big_data_warning: proceed with the build even when the input
            exceeds `max_input_gb` or `max_input_vertices`, at your own risk (possible
            out-of-memory crash of the kernel or of the browser).
        :type override_big_data_warning: bool
        """
        t_start = time.perf_counter()

        if not isinstance(df, pl.DataFrame):
            df = pl.from_pandas(df)

        self._check_input_size(name, df, partitions, dimension_max_cardinality,
                               max_input_gb, max_input_vertices, override_big_data_warning)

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
            partitions=partitions,
        )

        self.source_polars_schemas[name] = df.schema

        if selected_by is not None:

            if isinstance(selected_by, str):
                if selected_by == "polygon":
                    selected_by = ["polygon"]
                elif selected_by == "bounds":
                    selected_by = ["bounds"]
                elif selected_by == "click":
                    selected_by = ["click"]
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
            if "click" in selected_by:
                self.click_selectable_sources.append(name)
            if ("bounds" not in selected_by) and ("polygon" not in selected_by) and ("click" not in selected_by):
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

    def _check_input_size(self, name, df, partitions, max_cardinality,
                          max_input_gb, max_input_vertices, override):
        """
        Big-input guard. Two limits, two failure modes:

        - `max_input_gb` guards the BUILD: the build materializes the data into an
          in-memory DuckDB table (plus a per-zoom cascade that coexists with it), so an
          input well above available RAM can take the whole environment down. With
          `partitions` the build processes one partition at a time, so the LARGEST
          partition (not the total) is what's measured.
        - `max_input_vertices` guards the BROWSER: line/polygon vertices are what make
          the rendered GeoJSON large (the whole dataset is rendered at coarsest zoom on
          load), and tens of MB of JSON can OOM the browser from a small dataframe.
          Measured over the WHOLE input (partitioning doesn't shrink the rendered
          payload). POINT rows don't count.

        Either limit tripping raises unless `override_big_data_warning=True`.
        """
        violations = []

        est_bytes = None
        largest_rows = None
        if max_input_gb is not None:
            est_bytes = df.estimated_size(unit="b")
            if partitions and df.height:
                largest_rows = df.group_by(partitions, maintain_order=False).len()["len"].max()
                est_bytes = est_bytes * largest_rows / df.height
            if est_bytes > max_input_gb * 1e9:
                scope = (f"largest partition {largest_rows:,} rows" if partitions
                         else f"{df.height:,} rows")
                violations.append(
                    f"  - estimated size ~{est_bytes / 1e9:.1f} GB ({scope}) exceeds the "
                    f"{max_input_gb:g} GB limit (max_input_gb)"
                )

        est_vertices = None
        if max_input_vertices is not None and "geom" in df.columns:
            est_vertices = estimate_non_point_vertices(df["geom"])
            if est_vertices > max_input_vertices:
                violations.append(
                    f"  - estimated {est_vertices:,} line/polygon vertices exceeds the "
                    f"{max_input_vertices:,} limit (max_input_vertices)"
                )

        if not violations:
            return

        if override:
            LOGGER.info("add_data %r: input exceeds the big-input guard (%s); building anyway "
                        "(override_big_data_warning)", name, "; ".join(v.strip() for v in violations))
            return

        suggestions = suggest_partition_columns(df, max_cardinality)
        LOGGER.info("add_data %r: input exceeds the big-input guard (%s); refusing to build "
                    "(suggested partitions: %s)", name, "; ".join(v.strip() for v in violations),
                    suggestions)
        options = []
        if any("max_input_gb" in v for v in violations):
            options.append(
                f"  - partition the build (each partition is built separately, bounding "
                f"build memory):\n      add_data({name!r}, df, partitions={suggestions!r})"
                if suggestions else
                "  - partition the build on a low-cardinality column (bounds build memory "
                "to the largest partition)"
            )
        if any("max_input_vertices" in v for v in violations):
            options.append(
                f"  - subset or simplify the data first (partitioning does NOT shrink the "
                f"rendered payload - the whole dataset is drawn at coarsest zoom on load), "
                f"e.g. add_data({name!r}, df.sample(100_000))"
            )
        options.append(
            f"  - proceed at your own risk: add_data({name!r}, df, override_big_data_warning=True)"
        )
        raise ValueError(
            f"add_data({name!r}): input is too large to build/render safely.\n"
            + "\n".join(violations) + "\n"
            "The size limit guards the build (an in-memory DuckDB table plus a per-zoom "
            "simplification cascade, which can exhaust memory and crash the "
            "kernel/environment); the vertex limit guards the browser (line/polygon "
            "vertices are what make the pushed GeoJSON large, and tens of MB of it can "
            "run the browser out of memory).\n"
            "Options:\n"
            + "\n".join(options)
        )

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
