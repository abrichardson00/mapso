"""DataSourcesMixin: data methods for Map (see map.py). Mixed into Map; relies on the
shared instance state set up in Map.__init__."""

import os
import time
from typing import Literal

from duckdb import DuckDBPyRelation

from mapso.config import MAX_INPUT_VERTICES
from mapso.logs import LOGGER
from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT, ensure_spatial
from mapso.map.inputs import resolve, resolve_geometry
from mapso.map.inputs.guard import check_input_size
from mapso.map.sources import DynamicDataFrameSource, ParquetSource
from mapso.map.sources.parquet.storage import resolve_encoding

_SELECTION_MODES = ("bounds", "polygon", "click")


def _normalise_selected_by(selected_by) -> list[str]:
    if selected_by is None:
        return []
    modes = [selected_by] if isinstance(selected_by, str) else list(selected_by)
    bad = [m for m in modes if m not in _SELECTION_MODES]
    if bad or not modes:
        raise ValueError(f"Provided selected_by: {selected_by!r} is not valid; "
                         f"use any of {list(_SELECTION_MODES)}")
    return modes


class DynamicData:
    """
    A handle on one dynamic source, as :meth:`DataSourcesMixin.add_dynamic_data` returns
    it: ``set_data`` / ``clear`` without going through the map object.

    That matters in marimo, which re-runs every cell that NAMES a UI element when its
    value changes - and a ``MarimoMap``'s value changes on every pan. A cell that only
    writes to a dynamic layer can hold this handle instead of the map, and re-runs only
    when what it computes from changes::

        trajectory = m.add_dynamic_data("trajectory")   # in the map's cell
        ...
        trajectory.set_data(selected_rows)              # elsewhere: no `m` in sight
    """

    def __init__(self, map, name: str):
        self._map = map
        self.name = name

    def set_data(self, data, geometry=None, crs=None) -> "DynamicData":
        """Replace the source's data (anything add_data accepts), or empty it with None;
        see :meth:`DataSourcesMixin.set_data`."""
        self._map.set_data(self.name, data, geometry=geometry, crs=crs)
        return self

    def clear(self) -> "DynamicData":
        """Empty the source, keeping its columns: ``set_data(None)``."""
        return self.set_data(None)

    def __repr__(self) -> str:
        return f"DynamicData({self.name!r})"


class DataSourcesMixin:

    def add_data(
        self,
        name: str,
        data=None,
        *,
        geometry=None,
        crs=None,
        selected_by: Literal["bounds", "polygon", "click"] | list[Literal["bounds", "polygon", "click"]] | None = None,
        storage: str = "auto",
        persist_parquet_files: bool = False,
        dimensions: list[str] | None = None,
        dimension_max_cardinality: int = 50,
        parse_dates: dict | None = None,
        simplification=None,
        partitions: list[str] | None = None,
        parquet_url: str | None = None,
        max_input_gb: float = 2.0,
        max_input_vertices: int = MAX_INPUT_VERTICES,
        override_big_data_warning: bool = False,
        rebuild: bool = False,
        refresh: Literal["auto", "always", "never"] = "auto",
        fingerprint=None,
        render: Literal["geojson", "mvt"] | None = None,
        df=None,
        **input_options,
    ):
        """
        Add a dataset as a data source that can be queried and rendered on the map.

        :param name: A name for the data so that layers/filters etc can refer to it.
        :type name: str
        :param data: The input. Any of: a polars / pandas / geopandas / pyarrow frame; a
            path or URL to a CSV, parquet / GeoParquet, JSON or GDAL vector file (GeoPackage,
            Shapefile, GeoJSON, ...), a glob or a directory of parquet - local, http(s),
            s3, gs or az; a SQL query string or the name of a table on the map's DuckDB
            connection; a DuckDBPyRelation; ``(connection, 'table')``; an ibis table on any
            backend. See :mod:`mapso.map.inputs`.
        :param geometry: Where the geometry is, when auto-detection can't tell: a column
            name (WKT / WKB / GeoJSON / GEOMETRY / H3 cell), or ``('lon_col', 'lat_col')``.
            Auto-detection recognises GEOMETRY-typed columns, conventional geometry column
            names, WKT in any text column, latitude/longitude pairs (including prefixed
            pairs and x/y) and start/end pairs as lines.
        :param crs: The input's CRS when it is not WGS84, e.g. ``27700`` or ``'EPSG:3857'``;
            geometry is reprojected to EPSG:4326.
        :param selected_by: How the dataset can be queried back from the map: 'bounds'
            (the visible area), 'polygon' (drawn polygons) and/or 'click' (the feature at
            the last click point, via get_clicked_data).
        :type selected_by: Literal['bounds', 'polygon', 'click'] | list[Literal['bounds', 'polygon', 'click']]
        :param storage: The tile encoding: 'geoparquet' (default; WKB geometry, standard
            GeoParquet) or 'parquet' (GeoJSON-text geometry).
        :type storage: str
        :param persist_parquet_files: When True the parquet tiles are written to
            ./temp/{name}/ (persisted, inspectable, and reused on a rerun via the build
            cache) instead of a throwaway temp dir.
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
            {col}={value} directory (hive layout). This bounds the build's peak memory to
            the largest partition, and reads prune to the directories matching an active
            filter on a partition column. Partition columns must be null-free, have at
            most `dimension_max_cardinality` distinct values, and hold path-safe values;
            they are added to the source's dimensions.
        :type partitions: list[str]
        :param parquet_url: read the source's parquet tiles from a remote location
            instead of writing them locally: the tiles must already exist there, built by
            this same pipeline from the same data and options. Supported: http(s)://
            (DuckDB's httpfs extension) and Azure Blob Storage az:// / abfss:// (its azure
            extension); s3:// and gs:// also work. Incompatible with
            persist_parquet_files; partitioned tiles can't be read over plain http(s).
        :type parquet_url: str
        :param max_input_gb: big-input guard - if the estimated input size exceeds this
            many GB, add_data raises instead of building. With `partitions`, the LARGEST
            partition is what's measured. None disables the guard.
        :type max_input_gb: float
        :param max_input_vertices: big-input guard - if the estimated total number of
            line/polygon vertices exceeds this, add_data raises. Vertex count is what
            drives the size of the GeoJSON pushed to the browser; POINT rows don't count.
            Measured over the WHOLE input. None disables the guard.
        :type max_input_vertices: int
        :param override_big_data_warning: proceed with the build even when the input
            exceeds `max_input_gb` or `max_input_vertices`, at your own risk.
        :type override_big_data_warning: bool
        :param rebuild: ignore any cached build and run the pipeline again (same as
            ``refresh='always'``).
        :type rebuild: bool
        :param refresh: when the tiles persist, what to do with a previous build of this
            source: 'auto' (default) reuses it while the input's fingerprint and the build
            settings still match and rebuilds otherwise; 'always' rebuilds every call;
            'never' reuses whatever is there without checking the data (for inputs whose
            fingerprint is expensive and that you know are static). See also
            :meth:`refresh`.
        :param fingerprint: an explicit version tag for the build cache (any string): the
            build is reused as long as you pass the same tag. Overrides the automatic
            content/metadata fingerprint - for remote data with no cheap freshness signal.
        :param render: how the map draws this source: 'geojson' (the viewport's features
            pushed to the browser as GeoJSON) or 'mvt' (vector tiles the browser requests
            one at a time, encoded by DuckDB's ST_AsMVT - smaller payloads, and MapLibre
            caches and drops tiles itself). Defaults to the Map's `render`. Doesn't change
            the build: both draw from the same pyramid.
        :param input_options: reader options for file inputs (``hive_partitioning=True``,
            ``header=False``, ...) or ``version_column=`` for an ibis input.
        """
        t_start = time.perf_counter()
        if data is None:
            if df is None:
                raise TypeError("add_data() needs the input as its second argument")
            data = df  # the old keyword

        con = ensure_spatial(self.duckdb_con)  # geometry detection, the guard and the build
        data_input = resolve(data, con, **input_options)
        from_sql = data_input.from_sql(con)
        spec = resolve_geometry(con, from_sql, data_input.schema(con), geometry=geometry, crs=crs)
        check_input_size(con, name, data_input, spec, partitions, dimension_max_cardinality,
                         max_input_gb, max_input_vertices, override_big_data_warning)

        resolve_encoding(storage)  # fail on a bad value before any work
        render = self._check_render_mode(render)
        self.sources[name] = ParquetSource(
            name,
            con,
            data_input,
            geometry=spec,
            storage=storage,
            dimensions=dimensions,
            dimension_max_cardinality=dimension_max_cardinality,
            persist_parquet_files=persist_parquet_files,
            parse_dates=parse_dates,
            simplification=simplification,
            partitions=partitions,
            parquet_url=parquet_url,
            rebuild=rebuild or refresh == "always",
            refresh=refresh,
            fingerprint=fingerprint,
            render=render,
        )
        # remembered so refresh() can rebuild with the same options. dict(...) rather
        # than a literal on purpose: these are the add_data kwargs it is splatted back into
        self._source_specs[name] = dict(  # noqa: C408
            data=data_input, geometry=spec, crs=None, selected_by=selected_by, storage=storage,
            persist_parquet_files=persist_parquet_files, dimensions=dimensions,
            dimension_max_cardinality=dimension_max_cardinality, parse_dates=parse_dates,
            simplification=simplification, partitions=partitions, parquet_url=parquet_url,
            max_input_gb=max_input_gb, max_input_vertices=max_input_vertices,
            override_big_data_warning=override_big_data_warning, refresh=refresh,
            fingerprint=fingerprint, render=render,
        )

        self._register_source(name, selected_by)

        LOGGER.info("add_data %r: %.3fs total (incl. source build)", name,
                    time.perf_counter() - t_start)

    def refresh(self, name: str, force: bool = False) -> bool:
        """
        Re-check a source's input and rebuild its tiles if the data changed.

        The freshness test is the same fingerprint the build cache uses (see
        ``add_data(refresh=...)``): a file's size/mtime, a query's or ibis table's row
        count / version column / content hash, a frame's row hash. Nothing happens when
        the fingerprint still matches the persisted build, so this is cheap to call on a
        schedule or at the top of a notebook. Layers keep their styling; their data is
        re-pushed after a rebuild.

        :param name: the source to refresh.
        :param force: rebuild even when the fingerprint matches.
        :returns: True when the source was rebuilt.
        """
        spec = self._source_specs.get(name)
        if spec is None:
            raise ValueError(f"{name!r} is not a source created by add_data")
        source = self.sources[name]
        if not force and not source.is_stale():
            LOGGER.info("refresh %r: input unchanged, nothing to do", name)
            return False
        # the base add_data, deliberately: a UI subclass's override also re-adds the maplibre
        # source to the widget, and it already exists there
        DataSourcesMixin.add_data(self, name, rebuild=True, **spec)
        if getattr(self, "m", None) is not None:
            self.push_world_cache(name)
        LOGGER.info("refresh %r: rebuilt", name)
        return True

    def _register_source(self, name: str, selected_by):
        """Wire a freshly built source into the map: selection modes, layer/filter slots
        and render state. Shared by add_data and add_overture - everything here is about
        the map's bookkeeping, not about where the source's data came from."""
        modes = _normalise_selected_by(selected_by)
        if "polygon" in modes and name not in self.polygon_selectable_sources:
            self.polygon_selectable_sources.append(name)
        if "polygon" in modes:
            self.data_in_drawn_polygons[name] = {}
        if "bounds" in modes:
            if name not in self.bound_selectable_sources:
                self.bound_selectable_sources.append(name)
            # start with an empty relation carrying the real get_data schema, so
            # get_data_in_bounds always returns a (lazy) DuckDBPyRelation - the same
            # type the view/filter refetch paths produce - rather than a polars frame.
            t = time.perf_counter()
            self.data_in_bounds[name] = self.sources[name].get_data(0, GLOBAL_MAP_BOUNDS_WKT).limit(0)
            LOGGER.info("add_data %r: bounds selection init %.3fs", name, time.perf_counter() - t)
        if "click" in modes and name not in self.click_selectable_sources:
            self.click_selectable_sources.append(name)

        self.layers.setdefault(name, {})
        self.filters.setdefault(name, {})

        # render state: the source's initial GeoJSONSource holds the whole-world
        # (coarsest-tile) dataset, built with no filters active
        self.world_layer_active[name] = True
        self.world_filter_sig[name] = self._source_filter_signature(name)
        self.render_state.pop(name, None)

    def add_overture(
        self,
        name: str,
        theme: str,
        type: str | None = None,
        bbox: tuple[float, float, float, float] | None = None,
        release: str = "latest",
        selected_by: Literal["bounds", "polygon", "click"] | list | None = None,
        storage=None,
        simplification=None,
        persist_parquet_files: bool = True,
        rebuild: bool = False,
        render: Literal["geojson", "mvt"] | None = None,
    ):
        """
        Add an `Overture Maps <https://overturemaps.org>`_ theme as a data source, without
        downloading a planet.

        Full-resolution features stream straight from Overture's public GeoParquet: each
        render reads only the part files the viewport intersects (their STAC catalogue
        publishes a bbox per file), so nothing full-resolution is stored locally and the
        data is always current with the release. Coarse zooms render from a local tile
        pyramid built once over `bbox` by the ordinary simplification pipeline.

        A viewport too wide to stream renders nothing rather than scanning hundreds of
        remote files - check ``map.sources[name].streaming_blocked`` to tell the user to
        zoom in. See :class:`~mapso.map.sources.overture.OvertureStorage` to change the
        split (e.g. keep full resolution on disk too, or skip the pyramid entirely).

        :param name: A name for the data so that layers/filters can refer to it.
        :type name: str
        :param theme: Overture theme: 'buildings', 'places', 'divisions',
            'transportation' or 'addresses'.
        :type theme: str
        :param type: The type within the theme (e.g. 'building', 'place',
            'division_area'); defaults to the theme's usual one.
        :type type: str
        :param bbox: (west, south, east, north) in degrees - the area the local zoom
            pyramid is built over. Required unless storage.tiles == 'none'.
        :type bbox: tuple[float, float, float, float]
        :param release: An Overture release id, or 'latest' (default) to resolve the
            current one from their STAC catalogue. Only the most recent couple of
            releases stay on S3, so pin one only if you keep it up to date.
        :type release: str
        :param selected_by: As for :meth:`add_data`.
        :param storage: An :class:`~mapso.map.sources.overture.OvertureStorage` choosing
            where each resolution's bytes come from. Defaults to streaming full
            resolution and building the pyramid locally.
        :param simplification: As for :meth:`add_data`.
        :param persist_parquet_files: Keep the pyramid in ``temp/{name}/`` so a rerun
            reuses it (default True - the download is the slow part). One directory per
            source name, reused when the cached bbox contains the requested one.
        :type persist_parquet_files: bool
        :param rebuild: Ignore any cached pyramid and rebuild it.
        :type rebuild: bool
        :param render: As for :meth:`add_data`.
        """
        t_start = time.perf_counter()
        from mapso.map.sources.overture import OvertureSource

        self.sources[name] = OvertureSource(
            name,
            self.duckdb_con,
            theme=theme,
            type=type,
            bbox=bbox,
            release=release,
            storage=storage,
            simplification=simplification,
            persist_parquet_files=persist_parquet_files,
            rebuild=rebuild,
            render=self._check_render_mode(render),
        )
        self._register_source(name, selected_by)

        LOGGER.info("add_overture %r: %.3fs total (incl. source build)", name,
                    time.perf_counter() - t_start)

    def export_tiles(self, name: str, directory) -> str:
        """
        Write a source's built tile pyramid to `directory` as a tile set: its parquet files
        plus a ``tileset.json`` manifest. :meth:`add_tiles` reads it back - on a map with
        neither the original data nor DuckDB's spatial extension, e.g. a marimo notebook
        exported to WASM (put the directory in the notebook's ``public/`` folder).

        :param name: a source added with add_data (not partitioned).
        :param directory: where to write; created if missing.
        :returns: the directory, as a string.
        """
        from mapso.map.sources.tileset import export_tileset

        source = self.sources.get(name)
        if not isinstance(source, ParquetSource):
            raise ValueError(f"{name!r} is not a built source")
        return str(export_tileset(source, directory))

    def export_pmtiles(self, name: str, path, min_zoom: int = 0, max_zoom: int | None = None, *,
                       filtered: bool = True, max_tiles: int | None = None, budget: int | None = None,
                       layers: tuple[str, ...] = ("features", "centroids"), columns=None) -> dict:
        """
        Write a source's vector tiles to ONE PMTiles file, for a website with no Python:
        plain MapLibre GL JS reads it with the pmtiles protocol, from any static host that
        answers HTTP Range requests (see :meth:`export_html` for a ready page). Needs the
        optional ``pmtiles`` package and DuckDB's spatial extension.

        The tiles are the ones the live map serves (``render="mvt"``): the same pyramid
        level per zoom, per-tile feature budget, and the two MVT layers ``features`` and
        ``centroids``. Every tile from `min_zoom` to `max_zoom` that a feature's bounding
        box touches is encoded; empty ones are skipped.

        :param name: a built source (add_data, or add_tiles where spatial is available).
        :param path: the .pmtiles file to write (its folder is created).
        :param min_zoom: the coarsest zoom written (default 0).
        :param max_zoom: the deepest zoom written; MapLibre over-zooms it beyond. Default:
            one past the pyramid's top level for point data - the first zoom that reads
            full resolution, which over-zooms exactly - and three past it for lines and
            polygons, whose vertices are quantised to each tile's grid (capped at 16). A
            source with no pyramid defaults to 10. The default gives way to `max_tiles`:
            it stops at the deepest zoom whose estimate fits (an explicit one raises).
        :param filtered: True (default) exports what the map shows now: its active
            server-side filters apply, as they do to the live tiles. False snapshots every
            row. Client-side filters are layer filters, carried by :meth:`export_html`.
        :param max_tiles: refuse when the tile count is ESTIMATED above this (default
            20,000): counts grow ~4x per zoom. Raise it when you mean it.
        :param budget: features per tile before a denser tile steps to a coarser level
            (default config.TILE_FEATURE_BUDGET, as for the live tiles).
        :param layers: the MVT layers written: "features" (fill / line / extrusion
            layers) and/or "centroids" (circle / heatmap / text). Default both.
        :param columns: the feature properties written (default all).
            ``n_geoms_aggregated`` and ``geom_type`` are always kept. export_html passes
            just what its layers and tooltips read - often most of the file.
        :returns: a summary: path, tiles written, bytes, zoom range, bounds, seconds.
        """
        from mapso.map import static_export

        options = {}
        if max_tiles is not None:
            options["max_tiles"] = max_tiles
        if budget is not None:
            options["budget"] = budget
        return static_export.export_pmtiles(self, name, path, min_zoom, max_zoom, filtered=filtered,
                                            layers=layers, columns=columns, **options)

    def export_html(self, names, directory, *, title: str | None = None, tooltips: bool = True,
                    **pmtiles_options) -> dict:
        """
        Export sources as a static web page: ``{directory}/index.html`` plus one
        ``{name}.pmtiles`` per source (:meth:`export_pmtiles`). The page is plain MapLibre
        GL JS + the pmtiles protocol (both from a CDN) drawing the map's current layers
        for those sources - their paint, layout, visibility and client-side filters - over
        the map's basemap, with hover tooltips. No filters, controls or selections: nothing
        behind the page re-queries the data.

        Serve the folder from any static host that supports HTTP Range requests (GitHub
        Pages, S3, Netlify, nginx; not ``file://``), or embed it with an iframe.

        :param names: a source name, or a list of them (drawn in the map's layer order).
        :param directory: the folder to write (created if missing).
        :param title: the page title (default: the source names).
        :param tooltips: include the layers' hover tooltips (default True).
        :param pmtiles_options: passed to :meth:`export_pmtiles` (min_zoom, max_zoom,
            filtered, max_tiles, budget).
        :returns: ``{"index": path, "pmtiles": {name: export_pmtiles summary}}``.
        """
        from mapso.map import static_export

        return static_export.export_html(self, names, directory, title=title, tooltips=tooltips,
                                         **pmtiles_options)

    def add_tiles(
        self,
        name: str,
        location,
        *,
        selected_by: Literal["bounds", "polygon", "click"] | list[Literal["bounds", "polygon", "click"]] | None = None,
        render: Literal["geojson", "mvt"] | None = None,
    ):
        """
        Add a tile set written by :meth:`export_tiles` as a read-only source. Needs no
        original data and no DuckDB spatial extension, so it works in Pyodide (WASM),
        where add_data cannot run yet.

        Layers, filters, synced controls and bounds / polygon / click selections work as
        for add_data (polygon and click selections run on shapely there, not the spatial
        extension). Each zoom shows the stored tile rows as they are (no render-time
        re-aggregation).

        :param name: a name for the source.
        :param location: the tile set's directory, or its URL (http/https - e.g.
            ``mo.notebook_location() / "public" / "quakes"`` in a WASM notebook). Read
            with HTTP range requests (httpfs natively; in Pyodide an XHR filesystem,
            which needs fsspec), so a viewport fetches only the row groups it needs;
            without either, each file is downloaded whole on first use.
        :param selected_by: as for :meth:`add_data`: 'bounds', 'polygon', 'click' or a list.
        :param render: as for :meth:`add_data`; 'mvt' needs the spatial extension, so
            without it (Pyodide) the tile set renders as GeoJSON.
        """
        from mapso.map.helpers import spatial_available
        from mapso.map.sources.tileset import TileSetSource

        render = self._check_render_mode(render)
        if render == "mvt" and not spatial_available():
            render = "geojson"
        t_start = time.perf_counter()
        self.sources[name] = TileSetSource(name, self.duckdb_con, location, render=render)
        self._register_source(name, selected_by)
        LOGGER.info("add_tiles %r: %.3fs total", name, time.perf_counter() - t_start)

    def read_parquet(self, path, hive_partitioning: bool = False) -> DuckDBPyRelation:
        """
        A lazy DuckDB relation over parquet file(s) - a local path or glob, a URL, or a list
        of them - on the map's connection: for the queries whose results you hand to
        :meth:`set_data` (``m.set_data("trajectory", trajectories.filter(f"mmsi = {mmsi}"))``).

        A URL is read with HTTP range requests (DuckDB's httpfs natively, mapso's range
        filesystem in Pyodide, where httpfs has no build), so a filter on a column the
        file is sorted by fetches the footer and the matching row groups, not the file.
        A plain HTTP server can't list a directory, so give a partitioned dataset there as
        the list of its files, with ``hive_partitioning=True``: the ``{col}={value}``
        directory names become columns, and a filter on them skips the other files
        without opening them.
        """
        from mapso.map.remote import readable_path

        paths = [path] if isinstance(path, (str, os.PathLike)) else list(path)
        files = ", ".join("'" + readable_path(self.duckdb_con, str(p)).replace("'", "''") + "'"
                          for p in paths)
        options = ", hive_partitioning = true" if hive_partitioning else ""
        return self.duckdb_con.sql(f"SELECT * FROM read_parquet([{files}]{options})")

    def add_dynamic_data(
        self,
        name: str,
        data=None,
        selected_by: Literal["bounds", "polygon", "click"] | list[Literal["bounds", "polygon", "click"]] | None = None,
        geometry=None,
        crs=None,
    ) -> DynamicData:
        """
        Create a 'dynamic' data source, whose data can be replaced at any time with
        ``set_data(name, data)`` - e.g. the result of a query on another source, re-run
        on every click. Its whole dataset is sent to the browser as GeoJSON on each
        ``set_data``, so keep it small (thousands of features, not millions): for large
        data use add_data(), which builds a zoom pyramid.

        :param name: name of the dynamic data source
        :param data: optional initial data (anything add_data accepts); omitted, the
            source starts empty
        :param selected_by: as for :meth:`add_data`: 'bounds', 'polygon', 'click' or a list
        :param geometry: as for add_data, for ``data``
        :param crs: as for add_data, for ``data``
        :returns: a :class:`DynamicData` handle (``.set_data`` / ``.clear``), for code
            that should update the source without referencing the map (see its docs)
        """
        self.sources[name] = DynamicDataFrameSource(name, self.duckdb_con)
        self._register_source(name, selected_by)
        if data is not None:
            self.set_data(name, data, geometry=geometry, crs=crs)
        return DynamicData(self, name)

    def set_data(self, name: str, data, geometry=None, crs=None):
        """
        Set the data for a dynamic data source.

        :param name: name of dynamic data source
        :type name: str
        :param data: The data to set the source to - anything add_data accepts - or None
            to empty it. Empty data (None, or an input with no rows) keeps the source's
            columns, so a layer coloured, sized or labelled by one keeps working.
        :param geometry: as for add_data.
        :param crs: as for add_data.
        """
        if name not in self.sources:
            raise ValueError(f"{name} not in self.sources...")
        if not isinstance(self.sources[name], DynamicDataFrameSource):
            raise ValueError(f"{name} is not a dynamic source. You can't set its data.")

        source: DynamicDataFrameSource = self.sources[name]
        source.set_data(data, geometry=geometry, crs=crs)
        self._push_source_data(name)
        # the bounds selection reads the data directly; polygon selections are cached
        # relations over the source's table, which still read the new rows
        for polygon_id in list(getattr(self, "drawn_polygons", {})):
            self._update_selection_data(name, polygon_id)
        # the layer control offers the source's columns to colour/size by: new data, new
        # columns (a dynamic source has none until its first set_data)
        self._sync_layer_control()

    def clear_data(self, name: str):
        """Empty a dynamic source, keeping its columns: ``set_data(name, None)``."""
        self.set_data(name, None)

    def _push_source_data(self, name: str, world: bool = False):
        """Push a source's current (or cached whole-world) GeoJSON to every layer on it and
        refresh their data-driven properties."""
        if self.is_tiled(name):  # the browser fetches a tiled source's data itself
            return
        if getattr(self, "m", None) is None:  # not shown yet: show() sends the data
            return
        source = self.sources[name]
        for layer_name, layer in self.layers[name].items():
            if world:
                geojson = source.world_centroid_geojson if layer.use_centroid else source.world_geojson
            else:
                geojson = source.data_centroid_geojson if layer.use_centroid else source.data_geojson
            self.m.set_data(layer_name, geojson)
            for property in layer.properties:
                self._update_layer_property(name, layer_name, property)

    def update_layer_data(self, name, data: DuckDBPyRelation):
        if name not in self.sources:
            raise ValueError(f"{name} not in self.sources...")
        if not isinstance(self.sources[name], ParquetSource):
            raise ValueError(f"{name} is not a built (add_data) source, so it has no layer data to replace.")

        self.sources[name].set_geojson_frame(data.pl())
        self._push_source_data(name)

    def push_world_cache(self, name):
        """
        Push the source's cached whole-world GeoJSON (snapshotted at add_data time, refreshed
        when filters change in the world regime - see refresh_world_cache) to its layers. No
        query, no re-assembly: the coarsest-tile dataset is zoom-independent, so the cached
        dict can be re-pushed verbatim when the map returns to whole-world view.
        A tiled source has no GeoJSON to push: its views refetch their tiles instead.
        """
        if self.is_tiled(name):
            self._invalidate_tiles(name)
            return
        self._push_source_data(name, world=True)

    def refresh_world_cache(self, name):
        """
        Snapshot the source's current (just-pushed) GeoJSON as the whole-world cache, stamped
        with the active server-side filter signature. Call after update_layer_data in the
        world regime, so a later crossing back to whole-world view can re-push without
        re-querying as long as the filters are unchanged.
        """
        self.sources[name].snapshot_world_cache()
        self.world_filter_sig[name] = self._source_filter_signature(name)
