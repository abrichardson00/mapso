"""
Remote tile access: a source's parquet tiles can live behind an http(s) URL or in Azure
Blob Storage instead of on local disk. DuckDB serves those reads natively through two
extensions (see mapso/map/sources/parquet_source.py, parquet_url=):

- httpfs: http://, https:// (plus s3:// and gs:// for free)
- azure:  az://, abfss://

Only READING is supported here. One limitation of the httpfs side: plain http(s) servers
cannot list directories, so a pattern with * is sent to the server literally (and 404s) -
which is why partitioned sources (whose reads are a glob over the {col}={value} dirs)
require an az:// / abfss:// (or s3:// / gs://) location. The extensions are installed and
loaded lazily - only when a remote location is actually used - so local-only maps never
touch the network for them.
"""
from urllib.parse import urlsplit

from mapso.logs import LOGGER

# URL scheme -> the DuckDB extension that serves it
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
    """
    INSTALL + LOAD the extension that serves `path` (idempotent; a no-op for local paths).
    Raises a RuntimeError with context if the extension can't be installed/loaded (e.g.
    no network on first install), so a remote source fails at add_data time rather than
    mid-render.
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


def join_url(base: str, *parts: str) -> str:
    """Join a base URL with path segments (exactly one slash between, no trailing slash)."""
    return "/".join([base.rstrip("/")] + [str(p) for p in parts])
