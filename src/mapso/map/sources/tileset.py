"""
Tile sets: a built source's pyramid, exported to a directory (or a URL) with a manifest,
and read back by a map that has neither the original data nor DuckDB's spatial extension.

    m.export_tiles("quakes", "public/quakes")      # natively, after add_data
    m.add_tiles("quakes", "public/quakes")         # anywhere - including Pyodide (WASM)

Why it exists: mapso builds its pyramid with DuckDB's spatial extension, which has no
Pyodide build yet (scripts/check_pyodide.py). READING a pyramid needs none of it - the
tiles are GeoParquet, which core DuckDB reads (its GEOMETRY type and ST_AsWKB are core
since 1.5); the viewport prune is plain numeric SQL over the stored xmin/xmax/ymin/ymax;
and GeoJSON for the browser comes from shapely (which Pyodide ships), registered as a
DuckDB function. So a tile set renders, filters, drives the synced controls and answers
bounds selections with spatial never loaded.

What a tile set does NOT do, compared with the source it was exported from:

- no render-time re-aggregation: the stored tile rows (one per bin x dimension values)
  are drawn as they are, rather than collapsed to one per bin. Counts and measures stay
  exact; there are just more, overlapping features where a bin holds several
  dimension combinations.
- polygon and click selections run on shapely instead of ST_* functions
  (selection_sql.py: ShapelySelectionSQL - same planar results, geometry as WKT).
- render="mvt" still needs spatial (ST_AsMVT), so it is used only where spatial is
  available; in Pyodide a tile set renders as GeoJSON.

Layout of a tile set directory: ``tileset.json`` + the parquet files it names, relative
to it (``full.parquet``, ``z{zoom}.parquet``).

A URL location is read with HTTP range requests, so a viewport fetches the parquet footer
and the row groups its bbox overlaps, never a whole file (the tiles are written in Hilbert
order, so a city's rows sit in a few row groups):

- natively through DuckDB's httpfs extension (map/remote.py loads it lazily);
- in Pyodide, which has no httpfs, through an fsspec filesystem doing synchronous-XHR
  range requests, registered on the connection (map/range_fs.py; needs fsspec).

When neither is available (httpfs can't be installed offline, fsspec is not installed) or
the first read through them fails, each file is downloaded whole on first use into a
local temp directory instead - the old behaviour, and still correct.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path

import pyarrow as pa
from duckdb import DuckDBPyConnection, DuckDBPyRelation

from mapso import config
from mapso.logs import LOGGER
from mapso.map.sources.parquet import ParquetSource
from mapso.map.sources.parquet.layout import SourceLayout
from mapso.map.sources.parquet.storage import Bbox, resolve_encoding
from mapso.map.sources.source import Source

TILESET_FORMAT = "mapso-tileset"
TILESET_VERSION = 1
TILESET_MANIFEST = "tileset.json"

# the DuckDB function a tile set's reads use to turn stored WKB into GeoJSON text
WKB_TO_GEOJSON = "mapso_wkb_to_geojson"


# ---- export -------------------------------------------------------------------------------

def export_tileset(source: ParquetSource, directory: str | os.PathLike) -> Path:
    """Copy a built source's parquet pyramid to `directory`, with a manifest naming the
    files relative to it. Returns the directory."""
    if getattr(source, "_partition_columns", None):
        raise NotImplementedError("exporting a partitioned source as a tile set is not supported yet")
    files = source.layout.parquet_files
    for key, path in files.items():
        if not isinstance(path, str) or not os.path.isfile(path):
            raise ValueError(
                f"{source.name!r}: its {key!r} tiles are not a local file ({path!r}), so they "
                "can't be exported (remote tiles and Overture's streamed full resolution "
                "are not copied)"
            )
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    relative = {}
    for key, path in files.items():
        name = "full.parquet" if key == "full" else f"z{key}.parquet"
        shutil.copyfile(path, out / name)
        relative[key] = name
    layout = SourceLayout(**{**source.layout.__dict__, "parquet_files": relative})
    manifest = {
        "format": TILESET_FORMAT,
        "version": TILESET_VERSION,
        "name": source.name,
        "storage": source._encoding.name,
        "layout": layout.to_json(),
    }
    (out / TILESET_MANIFEST).write_text(json.dumps(manifest, indent=2))
    LOGGER.info("export_tiles %r -> %s (%d files)", source.name, out, len(relative))
    return out


# ---- fetching ------------------------------------------------------------------------------

def _is_url(location: str) -> bool:
    return location.split("://", 1)[0] in ("http", "https")


def _fetch_bytes(url: str) -> bytes:
    """GET `url`, synchronously. In Pyodide there is no socket, so it goes through the
    browser: a synchronous XMLHttpRequest (allowed in the worker Pyodide runs in, and as a
    binary-safe text read on the main thread)."""
    if sys.platform == "emscripten":
        from pyodide.code import run_js  # only importable in Pyodide

        fetch = run_js("""(url) => {
            const xhr = new XMLHttpRequest();
            xhr.open("GET", url, false);
            xhr.overrideMimeType("text/plain; charset=x-user-defined");
            xhr.send(null);
            if (xhr.status >= 400) throw new Error(`GET ${url}: HTTP ${xhr.status}`);
            const text = xhr.responseText;
            const bytes = new Uint8Array(text.length);
            for (let i = 0; i < text.length; i++) bytes[i] = text.charCodeAt(i) & 0xff;
            return bytes;
        }""")
        return fetch(url).to_bytes()
    with urllib.request.urlopen(url) as response:  # noqa: S310 - the caller's URL
        return response.read()


def _wkb_to_geojson(wkb: pa.Array) -> pa.Array:
    """WKB -> GeoJSON text, vectorised with shapely (coordinates trimmed to
    GEOJSON_DECIMALS, as the spatial path's geojson_sql does)."""
    import shapely  # Pyodide ships it; imported here so a plain map never pays for it

    geoms = shapely.from_wkb(wkb.to_numpy(zero_copy_only=False))
    if config.GEOJSON_DECIMALS is not None:
        geoms = shapely.set_precision(geoms, 10 ** -config.GEOJSON_DECIMALS, mode="pointwise")
    return pa.array(shapely.to_geojson(geoms), type=pa.string())


def register_geojson_function(con: DuckDBPyConnection) -> None:
    """Register WKB_TO_GEOJSON on `con` (once)."""
    exists = con.execute(
        "SELECT count(*) FROM duckdb_functions() WHERE function_name = ?", [WKB_TO_GEOJSON]
    ).fetchone()[0]
    if not exists:
        con.create_function(WKB_TO_GEOJSON, _wkb_to_geojson, ["BLOB"], "VARCHAR", type="arrow")


# ---- the source -----------------------------------------------------------------------------

class TileSetSource(ParquetSource):
    """A read-only source over an exported tile set (see the module docstring)."""

    def __init__(self, name: str, con: DuckDBPyConnection, location: str | os.PathLike,
                 render: str = "geojson"):
        # Source.__init__ directly, like OvertureSource: the ParquetSource constructor IS
        # the build pipeline, and there is nothing to build
        Source.__init__(self, name)
        self.render = render
        self.con = con
        self._location = str(location).rstrip("/")
        self._remote = _is_url(self._location)
        self._local_dir = self._location if not self._remote else None
        # how a URL tile set's parquet is read: "httpfs", "range" (range_fs) or "download"
        self._range_fs = None  # the RangeFileSystem, in "range" mode
        self._remote_mode = self._choose_remote_mode() if self._remote else None

        manifest = json.loads(self._read_file(TILESET_MANIFEST))
        if manifest.get("format") != TILESET_FORMAT:
            raise ValueError(f"{self._location} is not a mapso tile set (no {TILESET_MANIFEST})")
        if manifest.get("version") != TILESET_VERSION:
            raise ValueError(f"{self._location}: tile set version {manifest.get('version')} "
                             f"is not supported (this mapso reads version {TILESET_VERSION})")
        self._encoding = resolve_encoding(manifest["storage"])
        layout = SourceLayout.from_json(manifest["layout"])
        # the logical file names stay relative; _read_sql maps them to a local file
        self.layout = layout

        # what the inherited read path expects of a built source
        self._partition_columns, self._partition_specs = [], []
        self._parquet_url = None
        self._parquet_dir = self._src_dir = None
        self._stable_dir = False
        self._from_cache = True  # stats read the parquet (there are no in-memory tables)
        self._geometry = None
        self._input = None

        register_geojson_function(con)
        try:
            self.scan_columns()  # the first real read: a failing range read surfaces here
        except Exception as err:
            if self._remote_mode in (None, "download"):
                raise
            LOGGER.warning("add_tiles %r: range reads (%s) failed (%s); downloading whole "
                           "files instead", name, self._remote_mode, err)
            self._remote_mode = "download"
            self.scan_columns()
        self._setup_render()
        LOGGER.info("add_tiles %r: %s (%d zoom levels)", name, self._location, len(layout.zoom_levels))

    # ---- files ----------------------------------------------------------------------

    def _read_file(self, relative: str) -> bytes:
        if self._remote:
            return _fetch_bytes(f"{self._location}/{relative}")
        return Path(self._location, relative).read_bytes()

    def _choose_remote_mode(self) -> str:
        """Range reads where they can be had, else whole-file downloads (module docstring)."""
        if sys.platform == "emscripten":
            try:
                from mapso.map.range_fs import register_range_fs
            except ImportError:
                LOGGER.warning("add_tiles %r: fsspec is not installed, so the tile set's files "
                               "are downloaded whole (micropip.install('fsspec') for range "
                               "reads)", self.name)
                return "download"
            try:
                self._range_fs = register_range_fs(self.con)
            except Exception as err:  # (a DuckDB without register_filesystem)
                LOGGER.warning("add_tiles %r: range reads unavailable (%s) - downloading "
                               "whole files instead", self.name, err)
                return "download"
            return "range"
        from mapso.map.remote import ensure_remote_extension

        try:
            ensure_remote_extension(self.con, self._location)
        except RuntimeError as err:
            LOGGER.warning("add_tiles %r: %s - downloading whole files instead", self.name, err)
            return "download"
        return "httpfs"

    def _remote_read_path(self, relative: str) -> str:
        """Where read_parquet reads a tile file of a URL tile set."""
        url = f"{self._location}/{relative}"
        if self._remote_mode == "httpfs":
            return url
        if self._remote_mode == "range":
            from mapso.map.range_fs import range_url

            return range_url(url)
        return self._local_path(relative)

    def _local_path(self, relative: str) -> str:
        """The tile file on local disk, downloaded on first use for a URL tile set."""
        if self._local_dir is None:
            self._local_dir = tempfile.mkdtemp(prefix=f"mapso_tiles_{self.name}_")
        path = os.path.join(self._local_dir, relative)
        if self._remote and not os.path.exists(path):
            data = _fetch_bytes(f"{self._location}/{relative}")
            with open(path + ".part", "wb") as f:
                f.write(data)
            os.replace(path + ".part", path)
            LOGGER.debug("tiles %s: fetched %s (%.1f MB)", self.name, relative, len(data) / 1e6)
        return path

    def _read_sql(self, path: str, bbox: Bbox | None = None) -> str:
        where = self._remote_read_path(path) if self._remote else self._local_path(path)
        where = where.replace("'", "''")
        return f"read_parquet('{where}')"

    def is_stale(self) -> bool:
        return False  # a tile set is a snapshot: re-export it to update it

    # ---- reads without spatial ------------------------------------------------------

    def _geojson_projection(self) -> str:
        """The stored columns with geometry as GeoJSON text - no ST_* beyond core's ST_AsWKB."""
        if self._encoding.name == "parquet":  # stored as GeoJSON text already
            return "* EXCLUDE (geometry, xmin, xmax, ymin, ymax), CAST(geometry AS VARCHAR) AS geometry"
        return (f"* EXCLUDE (geom, xmin, xmax, ymin, ymax), "
                f"{WKB_TO_GEOJSON}(ST_AsWKB(geom)) AS geometry")

    def _build_relation(self, path: str, is_raw: bool, bbox: str, filter_sql_string: str = "",
                        weight_sql: str = "1.0", full_res_filter_sql: str | None = None,
                        geometry: str = "geojson") -> DuckDBPyRelation:
        """The stored rows of the chosen file in the viewport, filtered - no render-time
        re-aggregation (that is ST_Union_Agg / ST_Collect; see the module docstring).
        ParquetSource.build_relation wraps it (the display labels)."""
        if geometry not in ("geojson", "geom"):
            raise ValueError(f"geometry must be 'geojson' or 'geom', not {geometry!r}")
        if full_res_filter_sql is None:
            full_res_filter_sql = filter_sql_string
        flt = full_res_filter_sql if is_raw else filter_sql_string
        projection = (self._geojson_projection() if geometry == "geojson"
                      else self._encoding.geom_projection)
        if not is_raw and weight_sql and weight_sql != "1.0":
            # a sub-bucket time selection scales the bucket's count, as the re-aggregation does
            projection += f", n_geoms_aggregated * ({weight_sql}) AS n_geoms_aggregated"
            projection = projection.replace("* EXCLUDE (", "* EXCLUDE (n_geoms_aggregated, ", 1)
        drop_bins = "" if is_raw else " EXCLUDE (lon_bin, lat_bin, geom_family)"
        return self.con.sql(f"""
            SELECT *{drop_bins} FROM (
                SELECT {projection} FROM {self._read_sql(path)} WHERE {bbox} {flt}
            )
        """)

    # ---- polygon / click selections without spatial ---------------------------------

    def selection_sql(self):
        """Selections run on shapely (selection_sql.py), not the spatial extension."""
        from mapso.map.selection_sql import ShapelySelectionSQL

        return ShapelySelectionSQL()

    def table_to_fetch(self, zoom, bbox: Bbox | None = None) -> str:
        """The selection read: the zoom's stored rows with `geom` as core GEOMETRY (the
        dialect reads it as WKB) and a placeholder `centroid` (the selection recomputes
        it), narrowed to `bbox` - a numeric prefilter, so shapely only tests candidates."""
        if self._encoding.name != "geoparquet":
            raise NotImplementedError(
                f"{self.name!r}: polygon and click selections on a tile set need WKB geometry "
                f"(storage='geoparquet'), not {self._encoding.name!r}")
        where = f" WHERE {bbox}" if bbox else ""
        return (f"(SELECT * EXCLUDE (xmin, xmax, ymin, ymax, centroid_lng, centroid_lat), "
                f"NULL::VARCHAR AS centroid FROM {self._read_sql(self._parquet_for_zoom(zoom))}{where})")
