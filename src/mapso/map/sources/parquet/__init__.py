"""
ParquetSource: the map data source for every geometry type.

The input is aggregated into a zoom pyramid of parquet files, grouped by spatial bin,
dimension columns and geometry family, and every render reads from those files. One
module per responsibility: build, cache, classify, stats, storage, render, tiles.
"""

from __future__ import annotations

import os
import tempfile

from duckdb import DuckDBPyConnection

from mapso.map.helpers import ensure_spatial
from mapso.map.inputs import DataInput, GeometrySpec, resolve, resolve_geometry
from mapso.map.remote import (
    SCHEME_TO_EXTENSION,
    ensure_remote_extension,
    remote_extension,
    url_scheme,
)
from mapso.map.sources.parquet.build import BuildMixin
from mapso.map.sources.parquet.cache import BuildCacheMixin
from mapso.map.sources.parquet.classify import ClassifyMixin
from mapso.map.sources.parquet.layout import MANIFEST_VERSION, SourceLayout
from mapso.map.sources.parquet.render import RenderMixin, geojson_collections
from mapso.map.sources.parquet.stats import StatsMixin, scan_column_stats
from mapso.map.sources.parquet.storage import (
    Bbox,
    GeometryEncoding,
    StorageMixin,
    bbox_sql_from_numbers,
    resolve_encoding,
)
from mapso.map.sources.parquet.tiles import TileMixin
from mapso.map.sources.source import Source
from mapso.simplification import DEFAULT_POLICY, SimplificationPolicy
from mapso.simplification.backends.duckdb import DuckDBBackend

__all__ = [
    "ParquetSource", "GeoParquetSource", "SourceLayout", "GeometryEncoding", "Bbox",
    "MANIFEST_VERSION", "bbox_sql_from_numbers", "geojson_collections", "scan_column_stats",
]


def _layout_property(field: str):
    """A read/write alias onto ``self.layout.<field>``."""
    return property(lambda self: getattr(self.layout, field),
                    lambda self, value: setattr(self.layout, field, value))


class ParquetSource(StorageMixin, BuildCacheMixin, ClassifyMixin, StatsMixin, RenderMixin,
                    TileMixin, BuildMixin, Source):
    """The unified parquet-backed, geometry-aware, cube-aggregating map source.

    :param name: source name on the map.
    :param con: the map's DuckDB connection.
    :param data: the input - anything :func:`mapso.map.inputs.resolve` accepts (a frame,
        a file path or URL, a SQL query, a DuckDB relation, an ibis table) or an already
        resolved DataInput.
    :param geometry: an explicit geometry hint (column name, ``(lon, lat)`` names or a
        GeometrySpec); auto-detected when omitted. Ignored when `data` was resolved with
        a geometry already (pass the GeometrySpec then).
    :param crs: the input's CRS when it is not EPSG:4326.
    :param storage: the geometry encoding of the tiles: 'geoparquet' (WKB, default) or
        'parquet' (GeoJSON text).
    :param dimensions: explicit dimension columns (auto-classified by cardinality when None).
    :param dimension_max_cardinality: a column with at most this many distinct values is
        auto-classified as a dimension.
    :param parquet_dir: where the tiles are written; ``persist_parquet_files`` puts them
        in ./temp/{name}/; the default is a throwaway temp dir.
    :param parse_dates: {column: strptime format} for ambiguous date-string columns.
    :param simplification: a SimplificationPolicy; DensityPolicy by default.
    :param partitions: low-cardinality columns to partition the build on.
    :param parquet_url: attach to tiles already built at a remote URL.
    :param rebuild: ignore a cached build.
    :param refresh: 'auto' / 'always' / 'never' - see Map.add_data.
    :param fingerprint: an explicit data fingerprint for the build cache.
    :param render: how the map draws the source: 'geojson' (viewport GeoJSON pushed over
        the widget comm) or 'mvt' (vector tiles). Not part of the build.
    """

    # layout-backed attributes (see SourceLayout)
    _parquet_files = _layout_property("parquet_files")
    _zoom_levels = _layout_property("zoom_levels")
    min_zoom_simplified = _layout_property("min_zoom_simplified")
    max_zoom_simplified = _layout_property("max_zoom_simplified")
    is_point_like = _layout_property("is_point_like")
    _dimensions = _layout_property("dimensions")
    _measures = _layout_property("measures")
    _passthrough = _layout_property("passthrough")
    _time_bucket = _layout_property("time_bucket")
    _partition_types = _layout_property("partition_types")

    def __init__(
        self,
        name: str,
        con: DuckDBPyConnection,
        data,
        geometry=None,
        crs=None,
        storage="auto",
        dimensions: list[str] | None = None,
        dimension_max_cardinality: int = 50,
        parquet_dir: str | None = None,
        persist_parquet_files: bool = False,
        parse_dates: dict | None = None,
        simplification: SimplificationPolicy | None = None,
        partitions: list[str] | None = None,
        parquet_url: str | None = None,
        rebuild: bool = False,
        refresh: str = "auto",
        fingerprint=None,
        render: str = "geojson",
    ):
        Source.__init__(self, name)
        self.render = render
        self.con = ensure_spatial(con)  # the build is ST_* throughout
        self.layout = SourceLayout()
        self._encoding = resolve_encoding(storage)
        self._parse_dates = parse_dates or {}
        self._policy = simplification or DEFAULT_POLICY()
        self._backend = DuckDBBackend(con)
        self._dimensions_override = dimensions
        self._dimension_max_cardinality = dimension_max_cardinality
        self._from_cache = False
        self._explicit_fingerprint = fingerprint
        self._refresh = refresh
        self._configure_storage(parquet_dir, persist_parquet_files, parquet_url, partitions)

        # the input, as one DuckDB relation, and its geometry
        self._input: DataInput = resolve(data, con)
        if isinstance(geometry, GeometrySpec):
            spec = geometry.with_crs(crs)
        else:
            spec = resolve_geometry(con, self._input.from_sql(con), self._input.schema(con),
                                    geometry=geometry, crs=crs)
        self._run_build(self._input, spec, rebuild)

    def _configure_storage(self, parquet_dir, persist_parquet_files, parquet_url, partitions):
        # with parquet_url nothing is stored locally: every read streams from the URL
        self._parquet_url = None
        if parquet_url is not None:
            if parquet_dir is not None or persist_parquet_files:
                raise ValueError(
                    "parquet_url reads the source's tiles from a remote location, so it "
                    "can't be combined with parquet_dir or persist_parquet_files "
                    "(which control the local tile write)"
                )
            if remote_extension(parquet_url) is None:
                raise ValueError(
                    f"parquet_url {parquet_url!r} is not a supported remote URL - use "
                    f"http(s)://, az:// or abfss:// (schemes: {', '.join(sorted(SCHEME_TO_EXTENSION))})"
                )
            self._parquet_url = parquet_url.rstrip("/")
            self._parquet_dir = None
        elif parquet_dir is not None:
            self._parquet_dir = parquet_dir
        elif persist_parquet_files:
            self._parquet_dir = os.path.join("temp")
        else:
            self._parquet_dir = tempfile.mkdtemp(prefix=f"mapsrc_{self.name}_")
        # the build cache is live only where the tiles persist
        self._stable_dir = parquet_dir is not None or persist_parquet_files
        self._src_dir = os.path.join(self._parquet_dir, self.name) if self._parquet_dir else None

        self._partition_columns: list[str] = list(partitions) if partitions else []
        self._partition_specs: list[dict] = []
        if self._parquet_url is not None:
            # a partition glob needs a directory listing, which http(s) can't do
            if self._partition_columns and url_scheme(self._parquet_url) in ("http", "https"):
                raise ValueError(
                    f"partitioned remote tiles can't be read over {url_scheme(self._parquet_url)}:// "
                    f"({self._parquet_url!r}): the read is a glob over the partition dirs, and "
                    "plain http(s) servers can't list directories. Use an az:// or abfss:// "
                    "(or s3:// / gs://) location for partitioned remote tiles."
                )
            # fail at add_data time, not mid-render
            ensure_remote_extension(self.con, self._parquet_url)

    # ---- freshness ----------------------------------------------------------------

    def _data_fingerprint(self, data_input=None) -> str:
        if self._explicit_fingerprint is not None:
            from mapso.map.inputs.fingerprint import explicit_fingerprint
            return explicit_fingerprint(self._explicit_fingerprint)
        return super()._data_fingerprint(data_input)

    @property
    def input(self) -> DataInput:
        """The resolved input this source was built from."""
        return self._input

    @property
    def geometry(self) -> GeometrySpec:
        """How the geometry column was derived from the input."""
        return self._geometry

    def is_stale(self) -> bool:
        """True when the input's fingerprint differs from the one this build was made from.

        Tiles read from a URL (parquet_url=) are never stale.
        """
        built = (self._cached_fingerprint() if self._cache_is_usable()
                 else getattr(self, "_built_fingerprint", None))
        if built is None:
            return False
        return built != self._data_fingerprint(self._input)

    @property
    def schema(self):
        """The polars schema of the data currently on the layer."""
        return getattr(self, "data_schema", None)


class GeoParquetSource(ParquetSource):
    """A ParquetSource with GeoParquet (WKB) tiles; the OvertureSource base."""

    def __init__(self, *args, storage="geoparquet", **kwargs):
        super().__init__(*args, storage=storage, **kwargs)
