"""
Remote reads: map a URL scheme to the DuckDB extension that serves it (httpfs or azure),
installed and loaded lazily on first use.

Plain http(s) can't list directories, so partitioned tiles need az://, s3:// or gs://.
"""
import sys
from urllib.parse import urlsplit

from mapso.logs import LOGGER

SCHEME_TO_EXTENSION = {
    "http": "httpfs",
    "https": "httpfs",
    "s3": "httpfs",
    "gs": "httpfs",
    "az": "azure",
    "azure": "azure",
    "abfss": "azure",
}


def url_scheme(path: str) -> str:
    """The lowercase URL scheme of `path` ('' for a local path)."""
    return urlsplit(path).scheme.lower()


def is_remote(path: str) -> bool:
    """True when `path` is a remote URL a supported extension can serve."""
    return url_scheme(path) in SCHEME_TO_EXTENSION


def remote_extension(path: str) -> str | None:
    """The DuckDB extension that serves `path`, or None for a local path."""
    return SCHEME_TO_EXTENSION.get(url_scheme(path))


def ensure_remote_extension(con, path: str) -> None:
    """INSTALL + LOAD the extension that serves `path`; a no-op for local paths.

    Raises RuntimeError if it can't be loaded, so a remote source fails at add_data time.
    """
    ext = remote_extension(path)
    if ext is None:
        return
    try:
        con.execute(f"INSTALL {ext};")
        con.execute(f"LOAD {ext};")
    except Exception as e:
        raise RuntimeError(
            f"could not load the DuckDB {ext!r} extension needed to read the remote "
            f"parquet tiles at {path!r}: {e}"
        ) from e
    LOGGER.debug("remote tiles: %s extension ready for %s", ext, path)


def readable_path(con, path: str) -> str:
    """The path DuckDB should read `path` by on `con`, loading the extension for a URL.

    In Pyodide (no httpfs) an http(s) URL becomes a range_fs path.
    """
    if sys.platform == "emscripten" and url_scheme(path) in ("http", "https"):
        from mapso.map.range_fs import range_url, register_range_fs

        register_range_fs(con)
        return range_url(path)
    ensure_remote_extension(con, path)
    return path


def join_url(base: str, *parts: str) -> str:
    """Join a base URL with path segments (exactly one slash between, no trailing slash)."""
    return "/".join([base.rstrip("/")] + [str(p) for p in parts])
