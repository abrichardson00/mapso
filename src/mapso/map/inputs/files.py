"""
Files as inputs: CSV, parquet / GeoParquet, JSON, and every vector format GDAL reads
(GeoPackage, Shapefile, GeoJSON, FlatGeobuf, KML...), locally or behind an http(s), s3,
gs or az URL, singly or as a glob / hive directory. DuckDB reads all of them natively, so
an input here is just the right table function call.

Nothing is copied: the CSV is parsed once into the base table, a parquet is scanned with
its own row-group pruning, a hive directory restores its partition columns. Reader
options (``hive_partitioning=True``, ``header=False``, ...) pass straight through to the
DuckDB reader as keyword arguments.
"""

from __future__ import annotations

import glob
import os
from pathlib import Path

from duckdb import DuckDBPyConnection

from mapso import config
from mapso.logs import LOGGER
from mapso.map.inputs.base import DataInput
from mapso.map.inputs.fingerprint import file_metadata_fingerprint, metadata_fingerprint
from mapso.map.remote import is_remote, readable_path

# extension -> DuckDB reader
_READERS = {
    ".csv": "read_csv", ".tsv": "read_csv", ".txt": "read_csv",
    ".parquet": "read_parquet", ".pq": "read_parquet", ".geoparquet": "read_parquet",
    ".json": "read_json_auto", ".jsonl": "read_json_auto", ".ndjson": "read_json_auto",
    ".geojson": "ST_Read", ".gpkg": "ST_Read", ".shp": "ST_Read", ".fgb": "ST_Read",
    ".kml": "ST_Read", ".gml": "ST_Read", ".gdb": "ST_Read",
}
# compressed suffixes are transparent to the CSV/JSON readers
_COMPRESSION = (".gz", ".zst", ".bz2", ".zip")

KNOWN_EXTENSIONS = tuple(_READERS)


def looks_like_path(value: str) -> bool:
    """A cheap test for 'this string names a file': a remote URL, a glob, an existing
    path, or a name ending in a known data extension."""
    if is_remote(value):
        return True
    if any(ch in value for ch in "*?[") and _extension(value) in _READERS:
        return True
    if os.path.exists(value):
        return True
    return _extension(value) in _READERS


def _extension(path: str) -> str:
    p = path.lower()
    for c in _COMPRESSION:
        if p.endswith(c):
            p = p[: -len(c)]
    return os.path.splitext(p)[1]


def _sql_kwargs(options: dict) -> str:
    parts = []
    for k, v in options.items():
        if isinstance(v, bool):
            parts.append(f"{k}={'true' if v else 'false'}")
        elif isinstance(v, (int, float)):
            parts.append(f"{k}={v}")
        elif isinstance(v, (list, tuple)):
            parts.append(f"{k}=[{', '.join(repr(str(x)) for x in v)}]")
        else:
            parts.append(f"{k}={str(v)!r}")
    return (", " + ", ".join(parts)) if parts else ""


class FileInput(DataInput):
    """One file, a glob, a directory of parquet, or a remote URL to any of those.

    :param path: local path / glob / directory, or a remote URL (http(s), s3, gs, az).
    :param reader: force a DuckDB reader ('read_csv', 'read_parquet', 'read_json_auto',
        'ST_Read'); inferred from the extension when omitted.
    :param options: keyword options passed to the reader verbatim.
    """

    kind = "file"

    def __init__(self, path: str | os.PathLike, reader: str | None = None, **options):
        super().__init__()
        self.path = str(path)
        self.remote = is_remote(self.path)
        self.options = options
        self._resolved = self._resolve_pattern()
        self.reader = reader or self._infer_reader()
        if self.reader == "read_csv":
            # WKT geometry columns blow past DuckDB's 2 MB default line limit
            self.options.setdefault("max_line_size", config.CSV_MAX_LINE_SIZE)
            self.options.setdefault("buffer_size", max(config.CSV_BUFFER_SIZE, self.options["max_line_size"]))

    # ---- what to read -------------------------------------------------------------

    def _resolve_pattern(self) -> str:
        """A directory means 'every parquet under it' (hive layout restored)."""
        if not self.remote and os.path.isdir(self.path):
            self.options.setdefault("hive_partitioning", True)
            return os.path.join(self.path, "**", "*.parquet")
        return self.path

    def _infer_reader(self) -> str:
        ext = _extension(self._resolved)
        reader = _READERS.get(ext)
        if reader is None:
            raise ValueError(
                f"can't tell how to read {self.path!r}: unknown extension {ext or '(none)'}. "
                f"Known: {', '.join(sorted(_READERS))}; or pass reader='read_csv' etc."
            )
        return reader

    @property
    def description(self) -> str:
        return f"{self.reader}({self.path!r})"

    def local_files(self) -> list[str]:
        """The local files the pattern matches (empty for remote inputs)."""
        if self.remote:
            return []
        if any(ch in self._resolved for ch in "*?["):
            return sorted(glob.glob(self._resolved, recursive=True))
        return [self._resolved] if os.path.exists(self._resolved) else []

    def from_sql(self, con: DuckDBPyConnection) -> str:
        path = self._resolved
        if self.remote:
            path = readable_path(con, path)  # (range reads in Pyodide)
        elif not self.local_files():
            raise FileNotFoundError(f"no file matches {self.path!r}")
        return f"{self.reader}({path!r}{_sql_kwargs(self.options)})"

    # ---- freshness / size ---------------------------------------------------------

    def fingerprint(self, con: DuckDBPyConnection) -> str:
        opts = repr(sorted(self.options.items()))
        if self.remote:
            # no stat over http; the URL plus the row count is what we can know cheaply
            # (parquet answers COUNT(*) from metadata). Pass fingerprint= to pin a version.
            return metadata_fingerprint(self.path, self.reader, opts, self.row_count(con))
        return file_metadata_fingerprint(self.local_files(), self.reader, opts)

    def size_estimate(self, con: DuckDBPyConnection) -> tuple[int, int]:
        rows = self.row_count(con)
        files = self.local_files()
        if files:
            nbytes = sum(os.path.getsize(f) for f in files)
            if self.reader == "read_parquet":
                nbytes *= 3  # parquet is compressed; the in-memory table is not
            return rows, int(nbytes)
        # remote: scale a sample's Arrow footprint to the row count
        return self.sampled_size_estimate(con)

    def __repr__(self) -> str:
        return f"<FileInput {self.description}>"


def file_input_from_pathlike(value) -> FileInput | None:
    """A FileInput when `value` is a Path or a path-looking string, else None."""
    if isinstance(value, Path):
        return FileInput(value)
    if isinstance(value, str) and looks_like_path(value):
        LOGGER.debug("input %r resolved as a file", value)
        return FileInput(value)
    return None
