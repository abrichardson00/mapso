"""
OvertureSource: map Overture Maps data without downloading a planet.

Overture publishes every theme as GeoParquet on public S3 (2.5 billion buildings, 74
million places). Two things make that usable as a live map source:

1. **Full resolution is never copied.** ``layout.parquet_files['full']`` points at
   Overture's own files, and each render picks only the part files the viewport intersects
   using the STAC catalogue's per-file bboxes (see catalog.py). A London viewport reads 2
   files of 512: 7s instead of 112s. Nothing full-resolution is written locally, so the
   data is always current with the release and costs no disk.

2. **Coarse zooms come from a local pyramid** built once over a bounding box. The bbox
   subset is pulled down, run through the ORDINARY simplification cascade (this source
   changes nothing about how tiles are built), and spilled to ``temp/{name}/``. Below the
   pyramid's top zoom the map renders those local tiles; above it, renders stream live.
   That cutoff is just ``max_zoom_simplified``, defaulting to zoom 12: deeper levels are
   close to full resolution, which is what streaming already gives you, so building them
   mostly costs disk. ``OvertureStorage(stream_cutoff_zoom=...)`` moves it, and ``None``
   hands the choice back to the simplification policy.

The split is configurable through :class:`OvertureStorage`, because it is a trade rather
than a fact: streaming full resolution costs you the selective-filter fallback (a filter
narrowing to one feature can't be rendered exactly from a viewport that is too wide to
stream), which ``full_res='local'`` buys back by spilling full resolution to disk too.

**The guard.** A viewport wider than the stream budget renders nothing rather than
scanning hundreds of remote files - ``streaming_blocked`` says so, for a UI to surface as
"zoom in". Zoom alone is not the test: a z14 viewport over Tokyo and one over open ocean
differ by orders of magnitude, and the widget's size changes what a zoom covers. The STAC
per-file row counts answer it for free, with no network and no query.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
import time
from dataclasses import dataclass
from typing import Literal

from duckdb import DuckDBPyConnection

from mapso.logs import LOGGER
from mapso.map.helpers import ensure_spatial
from mapso.map.inputs.geometry import GeometrySpec
from mapso.map.sources.overture.catalog import OvertureCatalog
from mapso.map.sources.overture.schema import resolve
from mapso.map.sources.parquet import GeoParquetSource, SourceLayout
from mapso.map.sources.parquet.storage import WKB
from mapso.map.sources.source import Source
from mapso.simplification import DEFAULT_POLICY, SimplificationPolicy
from mapso.simplification.backends.duckdb import DuckDBBackend

# layout.parquet_files['full'] placeholder meaning "Overture's own files, chosen per
# viewport". It is never a path on disk; _read_sql recognises it and expands it against
# the catalogue.
OVERTURE_REMOTE = "__overture_remote__"

# The OvertureStorage fields that change what gets BUILT. The others (max_stream_files,
# max_stream_area) only gate reads at render time, so tuning them must not throw away a
# perfectly good pyramid.
_BUILD_AFFECTING_STORAGE = ("tiles", "stream_cutoff_zoom")


@dataclass(frozen=True)
class OvertureStorage:
    """Where each resolution's bytes come from.

    :param full_res: ``'remote'`` streams full resolution from Overture (nothing written
        locally, always current); ``'local'`` also spills it to parquet, which costs disk
        but restores the selective-filter fallback at any viewport width.
    :param tiles: ``'local'`` builds the zoom pyramid over ``bbox``; ``'none'`` skips it
        entirely, so every zoom streams (only sensible for a small area).
    :param stream_cutoff_zoom: the pyramid's top zoom - the zoom above which renders
        stream live from Overture. Defaults to 12. Left to the simplification policy
        (``None``) the pyramid runs much deeper, but those deepest levels are close to
        full resolution and are the bulk of the cache, while full resolution is exactly
        what streaming already provides: capping a London places extract at z12 took it
        from ~115MB to ~38MB with nothing visibly different, because closer zooms simply
        stream instead. Raise it to trade disk for fewer live reads, or set ``None`` to
        let the policy choose.
    :param max_stream_files: refuse to stream a viewport intersecting more remote part
        files than this. File count is what drives remote I/O breadth: within a file
        DuckDB prunes row groups by bbox effectively, so the scan is roughly linear in
        files touched.
    :param max_stream_area: refuse to stream a viewport wider than this many square
        degrees. This is the screen-independent version of "zoom in far enough": a raw
        zoom threshold is useless because the same zoom covers different ground on
        different sized widgets, but viewport AREA is exactly what zoom was standing in
        for. 25 sq deg is roughly a z8 viewport - far wider than any zoom that streams.

        Note what is deliberately NOT used here: the summed row count of the intersecting
        files. It is a true upper bound, but a terrible predictor - a London buildings
        viewport bounds at 9.9M rows and streams in 7s, while a whole-world divisions
        viewport bounds at 1.1M and takes 31s, because per-row cost varies by an order of
        magnitude between themes (huge admin polygons vs points). Files and area both
        measure the thing that actually costs: how much remote data is in scope.
    """
    full_res: Literal["remote", "local"] = "remote"
    tiles: Literal["local", "none"] = "local"
    stream_cutoff_zoom: int | None = 12
    max_stream_files: int = 8
    max_stream_area: float = 25.0


class OvertureSource(GeoParquetSource):
    """An Overture theme as a map source (see module docstring).

    :param name: source name on the map.
    :param con: the map's DuckDB connection.
    :param theme: Overture theme, e.g. 'buildings', 'places', 'divisions'.
    :param type: type within the theme; defaults to the theme's usual one.
    :param bbox: (west, south, east, north) the local pyramid is built over. Required
        unless ``storage.tiles == 'none'``.
    :param release: Overture release id, or 'latest' to resolve the current one.
    :param storage: see :class:`OvertureStorage`.
    :param simplification: as for any source; defaults to DensityPolicy.
    :param persist_parquet_files: keep the pyramid in ``temp/{name}/`` (reusable across
        runs) rather than a throwaway temp dir.
    :param rebuild: ignore a cached pyramid and rebuild it.
    """

    _persist_full_res = False  # flipped in __init__ when storage.full_res == 'local'

    def __init__(
        self,
        name: str,
        con: DuckDBPyConnection,
        theme: str,
        type: str | None = None,
        bbox: tuple[float, float, float, float] | None = None,
        release: str = "latest",
        storage: OvertureStorage | None = None,
        simplification: SimplificationPolicy | None = None,
        persist_parquet_files: bool = True,
        rebuild: bool = False,
        render: str = "geojson",
    ):
        # Source.__init__ directly: the ParquetSource constructor IS the local build
        # pipeline (input -> base table -> cascade -> export), and an Overture source
        # replaces that with its own. Everything below the constructor is inherited.
        Source.__init__(self, name)
        self.render = render
        self.con = ensure_spatial(con)
        self.layout = SourceLayout()
        self.storage = storage or OvertureStorage()
        self._persist_full_res = self.storage.full_res == "local"
        self.theme, self.type, self._spec = resolve(theme, type)
        self._policy = simplification or DEFAULT_POLICY()
        self._backend = DuckDBBackend(con)
        self._encoding = WKB
        self.bbox = tuple(bbox) if bbox else None
        self.streaming_blocked = False

        if self.bbox is None and self.storage.tiles == "local":
            raise ValueError(
                f"add_overture({name!r}) needs a bbox=(west, south, east, north) to build "
                "its zoom pyramid over. Pass one, or set storage=OvertureStorage("
                "tiles='none') to stream every zoom (only workable for a small area)."
            )

        # inherited machinery expects these; an Overture source uses none of them
        self._parse_dates = {}
        self._partition_columns, self._partition_specs = [], []
        self._parquet_url = None
        self._input = None
        self._geometry = GeometrySpec("geometry", "geometry", ("geometry",), ("geometry",))
        # column roles come from the theme spec, not from cardinality probing
        self._dimensions_override, self._dimension_max_cardinality = None, 0
        self._from_cache = False
        self._explicit_fingerprint = None
        self._refresh = "auto"

        if persist_parquet_files:
            self._parquet_dir = os.path.join("temp")
        else:
            self._parquet_dir = tempfile.mkdtemp(prefix=f"mapsrc_{name}_")
        self._stable_dir = persist_parquet_files
        # one directory PER SOURCE NAME, not per bbox: re-running with a different box
        # replaces the pyramid instead of accumulating one copy per box ever tried
        self._src_dir = os.path.join(self._parquet_dir, self.name)

        t_start = time.perf_counter()
        self._catalog = OvertureCatalog(self.theme, self.type, release)
        self.release = self._catalog.release
        self.layout.parquet_files["full"] = OVERTURE_REMOTE

        if self.storage.tiles == "none":
            self.layout.min_zoom_simplified = self.layout.max_zoom_simplified = 0
            self.layout.zoom_levels = []
            self._classify_columns()
            LOGGER.info("%s: streaming every zoom from Overture (no local tiles)", self.name)
        else:
            fingerprint = self._data_fingerprint() if self._cache_is_usable() else None
            if fingerprint is None or rebuild or not self._load_cached_build(fingerprint):
                self._build_pyramid()
                if fingerprint is not None:
                    self._write_manifest(fingerprint)
            else:
                # a cache hit restores the layout - including the remote sentinel
                self.layout.parquet_files["full"] = OVERTURE_REMOTE

        self.scan_columns()
        self._setup_render()
        LOGGER.info("%s: Overture %s/%s release %s ready in %.3fs (tiles z%s-%s, "
                    "full resolution %s)", self.name, self.theme, self.type, self.release,
                    time.perf_counter() - t_start, self.layout.min_zoom_simplified,
                    self.layout.max_zoom_simplified, self.storage.full_res)

    # ---- remote reads -------------------------------------------------------------

    def _remote_projection(self) -> str:
        """Flatten Overture's nested schema to the columns the pipeline expects.

        This is the whole adapter. Overture's `geometry` is already a DuckDB GEOMETRY and
        its `bbox` is a STRUCT, so aliasing them to `geom` and flat xmin/xmax/ymin/ymax is
        enough to make the WKB encoding's existing read/selection projections work unchanged.
        """
        return ", ".join([
            *self._spec.select,
            "geometry AS geom",
            "bbox.xmin AS xmin", "bbox.xmax AS xmax",
            "bbox.ymin AS ymin", "bbox.ymax AS ymax",
            "ST_X(ST_Centroid(geometry)) AS centroid_lng",
            "ST_Y(ST_Centroid(geometry)) AS centroid_lat",
            "ST_Area_Spheroid(geometry) AS area",
            "1 AS n_geoms_aggregated",
            "CAST(ST_GeometryType(geometry) AS VARCHAR) AS geom_type",
        ])

    def _remote_urls(self, bbox=None) -> list[str]:
        """The Overture part files a read for `bbox` should touch.

        Falls back to the source's configured bbox when the caller has none (the selection
        path), and to a single file when nothing intersects - `read_parquet([])` is an
        error, and one footer read is the cheapest way to keep the relation's schema valid
        for a query that will return no rows anyway.
        """
        numbers = bbox.numbers if bbox is not None else self.bbox
        urls = self._catalog.urls_for(*numbers) if numbers else []
        if not urls:
            return [self._catalog.files[0].url]
        return urls[: self.storage.max_stream_files]

    def _read_sql(self, path: str, bbox=None) -> str:
        if path != OVERTURE_REMOTE:
            return super()._read_sql(path, bbox)
        urls = ", ".join(f"'{u}'" for u in self._remote_urls(bbox))
        return f"(SELECT {self._remote_projection()} FROM read_parquet([{urls}]))"

    def _can_read_raw(self, bbox) -> bool:
        """Is streaming full resolution for this viewport affordable? Pure metadata."""
        if self.storage.full_res == "local" and self._persist_full_res:
            return True  # it is on disk
        numbers = bbox.numbers if bbox is not None else self.bbox
        if numbers is None:
            return False
        west, south, east, north = numbers
        area = max(east - west, 0.0) * max(north - south, 0.0)
        n_files, _ = self._catalog.estimate(*numbers)
        ok = (n_files <= self.storage.max_stream_files
              and area <= self.storage.max_stream_area)
        self.streaming_blocked = not ok
        if not ok:
            LOGGER.debug("%s: viewport too wide to stream (%d files, %.1f sq deg)",
                         self.name, n_files, area)
        return ok

    # ---- build --------------------------------------------------------------------

    def _build_pyramid(self):
        """Pull the bbox subset once and run the ordinary cascade over it."""
        shutil.rmtree(self._src_dir, ignore_errors=True)
        west, south, east, north = self.bbox
        n_files, n_rows = self._catalog.estimate(*self.bbox)
        LOGGER.info("%s: building pyramid from %d Overture part file(s) (<= %s rows)",
                    self.name, n_files, f"{n_rows:,}")

        t = time.perf_counter()
        urls = ", ".join(f"'{u}'" for u in self._catalog.urls_for(*self.bbox))
        self.con.execute(f"DROP TABLE IF EXISTS {self.name};")
        self.con.execute(f"""
            CREATE TABLE {self.name} AS
            SELECT {", ".join(self._spec.select)},
                   geometry AS geom,
                   ST_Centroid(geometry) AS centroid,
                   ST_Area_Spheroid(geometry) AS area,
                   1 AS n_geoms_aggregated,
                   CAST(ST_GeometryType(geometry) AS VARCHAR) AS geom_type
            FROM read_parquet([{urls}])
            WHERE bbox.xmin <= {east} AND bbox.xmax >= {west}
              AND bbox.ymin <= {north} AND bbox.ymax >= {south}
        """)
        rows = self.con.sql(f"SELECT COUNT(*) FROM {self.name}").fetchone()[0]
        LOGGER.info("%s: downloaded %s features in %.3fs", self.name, f"{rows:,}",
                    time.perf_counter() - t)
        if rows == 0:
            raise ValueError(
                f"no Overture {self.theme}/{self.type} features in bbox {self.bbox} - "
                "check the ordering, which is (west, south, east, north)"
            )

        self._scan_data()
        layout = self.layout
        if self.storage.stream_cutoff_zoom is not None:
            layout.max_zoom_simplified = min(layout.max_zoom_simplified,
                                             self.storage.stream_cutoff_zoom)
            layout.min_zoom_simplified = min(layout.min_zoom_simplified, layout.max_zoom_simplified)
        self._classify_columns()
        self._generate_simplified_tables()
        self._export_parquet()  # writes the pyramid; 'full' keeps the remote sentinel
        self._drop_tables()

    def _classify_columns(self):
        """Roles come from the theme spec, not from probing.

        The inherited version runs COUNT(DISTINCT) per column to sort dimensions from
        measures - fine for a dataframe, impossible against Overture. The spec states them.
        """
        self._classify_declared(self._spec.dimensions, self._spec.measures, self._spec.passthrough)

    def _scan_sources(self):
        """Column stats come off the local tiles, never the 2.5-billion-row remote table.

        The finest tile is the closest thing to full resolution that is local and bounded;
        the coarsest supplies the n_geoms_aggregated spread, exactly as for any source.
        """
        layout = self.layout
        if not layout.zoom_levels:
            sample = (f"(SELECT * FROM {self._read_sql(OVERTURE_REMOTE)} "
                      f"LIMIT {self.FULL_RES_FALLBACK_MAX_ROWS})")
            return sample, None, f"DESCRIBE SELECT * FROM {sample}", self._SCAN_SKIP_COLUMNS
        base_src = self._read_sql(layout.parquet_files[max(layout.zoom_levels)])
        tile_src = self._read_sql(layout.parquet_files[min(layout.zoom_levels)])
        # describing a TILE (rather than a full-resolution file, as every other source
        # does) exposes the cube's own grouping columns - they are storage, not data
        skip = self._SCAN_SKIP_COLUMNS | {"lon_bin", "lat_bin", "geom_family"}
        skip |= {f"{m}_sum" for m in layout.measures}
        return base_src, tile_src, f"DESCRIBE SELECT * FROM {base_src}", skip

    # ---- build cache (the mechanism lives in ParquetSource) ----------------------

    def _data_fingerprint(self, data_input=None) -> str:
        """Overture's content hash. There is no dataframe to hash - but a release is
        IMMUTABLE (``release/2026-08-19.0/`` is a fixed set of files that never changes),
        so the release plus the exact part files this bbox pulls from is a true content
        hash of the input. A new Overture release changes it and the pyramid rebuilds.
        """
        urls = sorted(self._catalog.urls_for(*self.bbox)) if self.bbox else []
        # hashlib, not hash(): the builtin randomises string hashing per process, so the
        # fingerprint would differ on every run and never match the cache
        files = hashlib.sha256("\n".join(urls).encode()).hexdigest()[:12]
        return "|".join([
            self.release, self.theme, self.type,
            ",".join(f"{v:.6f}" for v in (self.bbox or ())),
            f"{len(urls)}f", files,
        ])

    def is_stale(self) -> bool:
        """A new Overture release (or a different bbox) changes the fingerprint."""
        if not self._cache_is_usable():
            return False
        return self._cached_fingerprint() != self._data_fingerprint()

    def _is_local_cache_file(self, path: str) -> bool:
        """The full-resolution entry is the OVERTURE_REMOTE sentinel, not a file on disk -
        there is nothing to check for, and checking would reject every cache hit."""
        return path != OVERTURE_REMOTE and super()._is_local_cache_file(path)

    def _build_signature(self) -> dict:
        """The inherited signature plus the storage fields that change the build."""
        signature = super()._build_signature()
        signature["overture_storage"] = {
            f: getattr(self.storage, f) for f in _BUILD_AFFECTING_STORAGE
        }
        signature["select"] = list(self._spec.select)
        return signature

    # ---- reporting ----------------------------------------------------------------

    def describe_zoom_regime(self, zoom: int | float) -> str:
        if not self._is_full_res(zoom):
            return super().describe_zoom_regime(zoom)
        # deliberately not evaluating the guard here: it depends on the VIEWPORT, which a
        # zoom alone does not determine, and _can_read_raw updates streaming_blocked as a
        # side effect - which a description has no business doing
        where = "full-res parquet" if self._persist_full_res else "Overture (remote)"
        levels = self.layout.zoom_levels
        if not levels:
            return f"{where}, streamed per viewport (no tiles; wide viewports render nothing)"
        return (f"{where}, streamed per viewport "
                f"(falls back to tile z{max(levels)} when too wide)")
