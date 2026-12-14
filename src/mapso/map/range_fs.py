"""
HTTP range reads for DuckDB where it has no httpfs - Pyodide (WASM).

A tile set served from a URL is mostly bytes a viewport never needs: DuckDB reads a
parquet file's footer, then only the row groups whose xmin/xmax/ymin/ymax statistics
overlap the viewport. Natively httpfs does that over HTTP. Pyodide's DuckDB has no httpfs,
but it does have ``con.register_filesystem``: an fsspec filesystem whose reads are HTTP
Range requests gives it the same access pattern (scripts/check_pyodide_range_reads.py
measured it: an Amsterdam viewport over a 403 MB roads tile fetched 26 MB).

    from mapso.map.range_fs import register_range_fs, range_url
    register_range_fs(con)                     # once per connection
    con.sql(f"SELECT count(*) FROM read_parquet('{range_url('https://host/z12.parquet')}')")

``range_url`` maps ``https://host/path`` to ``mapsorange://https/host/path``, so one
registered protocol serves both http and https (fsspec strips the protocol before a path
reaches the filesystem, so the scheme has to live in the path).

The transport is a function, ``(method, url, start, end) -> (status, payload)``:
- in Pyodide a synchronous XMLHttpRequest (no sockets there; a synchronous XHR is allowed
  in the worker Pyodide usually runs in, and is made binary-safe on the main thread with
  the x-user-defined charset),
- natively urllib - only used by the tests, since natively httpfs does the job.

Reads go through a small LRU of aligned blocks shared by every file on the filesystem, so
the footer and the row groups a re-render needs again are not fetched again (DuckDB opens
the file afresh for every query). A server that ignores Range (answers 200 with the whole
body) still works - the block is cut from the body - but logs a warning: nothing is saved.

Needs fsspec (pure Python; ``micropip.install("fsspec")`` in Pyodide). Import this module
only where it is used: mapso falls back to downloading whole files without it.
"""

from __future__ import annotations

import datetime
import logging
import sys
import threading
import urllib.request
import weakref
from collections import OrderedDict
from collections.abc import Callable

from fsspec.spec import AbstractBufferedFile, AbstractFileSystem

# mapso's logger (mapso.logs.LOGGER), by name: this module imports nothing from mapso, so
# scripts/check_pyodide_range_reads.py can run it in a Pyodide without mapso installed
LOGGER = logging.getLogger("mapso")

PROTOCOL = "mapsorange"
# bytes per cache block (a read's missing blocks go in ONE request, so a big read is one
# request at any size; small blocks waste less on small reads): 512 KB fetched 29 MB to
# read 10 vessels' trajectories (~100 scattered reads of ~34 KB), 128 KB 13.5 MB in about as
# many requests
BLOCK_SIZE = 128 * 1024
CACHE_BYTES = 64 * 1024 * 1024  # the block cache's cap, across all files

# (method, url, start, end_inclusive) -> (status, size for HEAD | bytes for GET)
Transport = Callable[[str, str, "int | None", "int | None"], tuple]


def range_url(url: str) -> str:
    """``https://host/path`` -> ``mapsorange://https/host/path`` (see the module docstring)."""
    scheme, rest = url.split("://", 1)
    return f"{PROTOCOL}://{scheme}/{rest}"


def _http_url(path: str) -> str:
    """The inverse of range_url, for a path with or without the protocol prefix."""
    if path.startswith(PROTOCOL + "://"):
        path = path[len(PROTOCOL) + 3:]
    scheme, rest = path.split("/", 1)
    return f"{scheme}://{rest}"


# ---- transports -----------------------------------------------------------------------

def xhr_transport() -> Transport:
    """A synchronous XMLHttpRequest, in Pyodide."""
    from pyodide.code import run_js  # only importable in Pyodide

    xhr = run_js("""(method, url, start, end) => {
        const x = new XMLHttpRequest();
        x.open(method, url, false);
        x.overrideMimeType("text/plain; charset=x-user-defined");
        if (start !== undefined && start !== null) x.setRequestHeader("Range", `bytes=${start}-${end}`);
        x.send(null);
        if (x.status >= 400) throw new Error(`${method} ${url}: HTTP ${x.status}`);
        if (method === "HEAD") return [x.status, Number(x.getResponseHeader("Content-Length"))];
        const t = x.responseText, b = new Uint8Array(t.length);
        for (let i = 0; i < t.length; i++) b[i] = t.charCodeAt(i) & 0xff;
        return [x.status, b];
    }""")

    def transport(method, url, start, end):
        status, payload = xhr(method, url, start, end)
        return int(status), (int(payload) if method == "HEAD" else payload.to_bytes())

    return transport


def urllib_transport(method, url, start, end):
    """The same contract over urllib (natively)."""
    request = urllib.request.Request(url, method=method)
    if start is not None:
        request.add_header("Range", f"bytes={start}-{end}")
    with urllib.request.urlopen(request) as response:  # noqa: S310 - the caller's URL
        if method == "HEAD":
            return response.status, int(response.headers["Content-Length"])
        return response.status, response.read()


def default_transport() -> Transport:
    return xhr_transport() if sys.platform == "emscripten" else urllib_transport


# ---- the filesystem -------------------------------------------------------------------

class RangeFile(AbstractBufferedFile):
    def _fetch_range(self, start, end):
        return self.fs.read_range(self.path, start, end, self.size)


class RangeFileSystem(AbstractFileSystem):
    """Read-only fsspec filesystem over HTTP Range requests (see the module docstring)."""

    protocol = PROTOCOL
    cachable = False  # one per transport; register_range_fs keeps it per connection

    def __init__(self, transport: Transport | None = None, block_size: int = BLOCK_SIZE,
                 cache_bytes: int = CACHE_BYTES, **kwargs):
        super().__init__(**kwargs)
        self.transport = transport or default_transport()
        self.block_size = block_size
        self.cache_bytes = cache_bytes
        self._blocks: OrderedDict[tuple[str, int], bytes] = OrderedDict()
        self._sizes: dict[str, int] = {}
        self._lock = threading.Lock()
        self._warned_no_range: set[str] = set()
        # what crossed the network, for logging and tests
        self.stats = {"requests": 0, "bytes": 0}

    def size_of(self, path: str) -> int:
        url = _http_url(path)
        if url not in self._sizes:
            _, size = self.transport("HEAD", url, None, None)
            self.stats["requests"] += 1
            self._sizes[url] = int(size)
        return self._sizes[url]

    def info(self, path, **kwargs):
        return {"name": self._strip_protocol(path), "size": self.size_of(path), "type": "file"}

    def modified(self, path):
        return datetime.datetime(2000, 1, 1)  # DuckDB asks; a tile set is a snapshot

    def glob(self, path, **kwargs):
        return [self._strip_protocol(path)]  # no directory listing over plain HTTP

    def ls(self, path, detail=True, **kwargs):
        info = self.info(path)
        return [info] if detail else [info["name"]]

    def _open(self, path, mode="rb", block_size=None, autocommit=True, cache_options=None, **kwargs):
        if mode != "rb":
            raise PermissionError(f"{PROTOCOL}:// is read-only")
        # no fsspec-level cache: read_range's shared block cache does that, across opens
        return RangeFile(self, path, mode, block_size=block_size or self.block_size,
                         cache_type="none", size=self.size_of(path))

    # ---- reads ------------------------------------------------------------------------

    def read_range(self, path: str, start: int, end: int, size: int) -> bytes:
        """Bytes [start, end) of `path`, assembled from cached aligned blocks."""
        end = min(end, size)
        if start >= end:
            return b""
        url = _http_url(path)
        first, last = start // self.block_size, (end - 1) // self.block_size
        missing = [b for b in range(first, last + 1) if (url, b) not in self._blocks]
        # one request per run of consecutive missing blocks
        runs: list[list[int]] = []
        for b in missing:
            if runs and runs[-1][-1] == b - 1:
                runs[-1].append(b)
            else:
                runs.append([b])
        for run in runs:
            self._fetch_blocks(url, run[0], run[-1], size)
        parts = []
        with self._lock:
            for b in range(first, last + 1):
                block = self._blocks.get((url, b))
                if block is None:  # evicted by our own fetch (a read larger than the cache)
                    block = self._fetch_blocks(url, b, b, size, keep=False)[0]
                else:
                    self._blocks.move_to_end((url, b))
                parts.append(block)
        data = b"".join(parts)
        offset = start - first * self.block_size
        return data[offset:offset + (end - start)]

    def _fetch_blocks(self, url: str, first: int, last: int, size: int, keep: bool = True) -> list[bytes]:
        lo = first * self.block_size
        hi = min((last + 1) * self.block_size, size) - 1
        status, data = self.transport("GET", url, lo, hi)
        self.stats["requests"] += 1
        self.stats["bytes"] += len(data)
        if status != 206:  # the server sent the whole file
            if url not in self._warned_no_range:
                self._warned_no_range.add(url)
                LOGGER.warning("range reads: %s ignored the Range header (HTTP %s); "
                               "every read transfers the whole file", url, status)
            data = data[lo:hi + 1]
        blocks = [data[i:i + self.block_size] for i in range(0, len(data), self.block_size)]
        if keep:
            with self._lock:
                for i, block in enumerate(blocks):
                    self._blocks[(url, first + i)] = block
                while len(self._blocks) * self.block_size > self.cache_bytes and self._blocks:
                    self._blocks.popitem(last=False)
        return blocks


# ---- registration ---------------------------------------------------------------------

_REGISTERED: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()


def register_range_fs(con, transport: Transport | None = None) -> RangeFileSystem:
    """Register a RangeFileSystem on `con` (once) and return it."""
    fs = _REGISTERED.get(con)
    if fs is None:
        fs = RangeFileSystem(transport)
        con.register_filesystem(fs)
        _REGISTERED[con] = fs
        LOGGER.debug("range reads: %s:// registered", PROTOCOL)
    return fs
