"""
Can Pyodide's DuckDB read a parquet file over HTTP RANGE requests - fetching only the
footer and the row groups a viewport needs, instead of the whole file?

    uv run --with playwright python scripts/check_pyodide_range_reads.py temp/roads/z12.parquet
    uv run --with playwright python scripts/check_pyodide_range_reads.py FILE --bbox 4.85 52.34 4.95 52.40

Why it matters: a tile set read from a URL in WASM (TileSetSource) downloads each file
whole, into Pyodide's in-memory filesystem, because Pyodide's DuckDB has no httpfs. That
caps a WASM demo at small pyramids. This script serves FILE from a Range-capable local
server, boots Pyodide in headless Chromium, registers an fsspec filesystem whose reads are
synchronous XHR range requests (`con.register_filesystem`), and runs a metadata count and
a viewport query (the numeric bbox prune the render uses), printing the bytes served
after each.

Findings (2026-12-09, Pyodide 314.0.8, DuckDB 1.5.1) on the Benelux roads pyramid:
- register_filesystem works in Pyodide. DuckDB needs info/glob/modified/_open from the
  filesystem; nothing else.
- COUNT(*) is one range request (the footer).
- An Amsterdam viewport over z12.parquet (403 MB, 3.0M rows) transfers 26 MB in 0.3s, over
  z7.parquet (53 MB) 9 MB.
- Most of that is the SORT ORDER, not the row-group size: the build writes
  ORDER BY ST_Y(centroid), ST_X(centroid), so each row group is a latitude band spanning
  the whole dataset's width. 10k-row groups alone: 25 MB. Hilbert order
  (ST_Hilbert on the bbox centre): 11 MB. See TODO -> "Large WASM demos".
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_pyodide import latest_pyodide  # noqa: E402
from serve_site import PagesLikeHandler, start  # noqa: E402

SERVED = PagesLikeHandler.served

PAGE = '<!doctype html><html><body><script src="{pyodide_url}pyodide.js"></script></body></html>'

# runs in Pyodide; prints JSON lines {"stage", "ok", "detail"}
CODE = r'''
import datetime, json, time
import duckdb
from fsspec.spec import AbstractBufferedFile, AbstractFileSystem
from pyodide.code import run_js

# a synchronous XHR: GET (optionally a byte range) returns the bytes, HEAD the size.
# Binary-safe on the main thread via the x-user-defined charset (as tileset._fetch_bytes).
_xhr = run_js("""(method, url, start, end) => {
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


class XHRFile(AbstractBufferedFile):
    def _fetch_range(self, start, end):
        status, data = _xhr("GET", self.fs.url(self.path), start, end - 1)
        if status != 206:
            raise OSError(f"{self.path}: the server ignored the Range header (HTTP {status})")
        return data.to_bytes()


class XHRFileSystem(AbstractFileSystem):
    protocol = "mapsohttp"  # mapsohttp://host/path -> http://host/path

    def url(self, path):
        return "http://" + self._strip_protocol(path)

    def info(self, path, **kwargs):
        _, size = _xhr("HEAD", self.url(path), None, None)
        return {"name": self._strip_protocol(path), "size": int(size), "type": "file"}

    def modified(self, path):
        return datetime.datetime(2000, 1, 1)  # DuckDB asks; a tile set never changes

    def glob(self, path, **kwargs):
        return [self._strip_protocol(path)]  # no listing over plain HTTP

    def ls(self, path, detail=True, **kwargs):
        info = self.info(path)
        return [info] if detail else [info["name"]]

    def _open(self, path, mode="rb", block_size=None, autocommit=True, cache_options=None, **kwargs):
        return XHRFile(self, path, mode, block_size=block_size or 512 * 1024,
                       cache_type="readahead", cache_options=cache_options)


def report(stage, ok, detail=""):
    print(json.dumps({"stage": stage, "ok": ok, "detail": str(detail)[:600]}))


con = duckdb.connect()
report("duckdb", True, duckdb.__version__)
try:
    con.register_filesystem(XHRFileSystem())
    report("register_filesystem", True)
except Exception as err:
    report("register_filesystem", False, repr(err))

url = "mapsohttp://__HOST__/__FILE__"
west, south, east, north = __BBOX__
for label, sql in [
    ("count (footer only)", f"SELECT count(*) FROM read_parquet('{url}')"),
    ("viewport rows + geometry", f"""
        SELECT count(*), sum(octet_length(ST_AsWKB(geom))) FROM read_parquet('{url}')
        WHERE xmin <= {east} AND xmax >= {west} AND ymin <= {north} AND ymax >= {south}"""),
]:
    try:
        t = time.time()
        rows = con.execute(sql).fetchall()
        report(label, True, f"{time.time() - t:.2f}s {rows}")
    except Exception as err:
        report(label, False, repr(err))
'''


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1].strip())
    parser.add_argument("file", type=Path, help="a mapso tile parquet (with xmin/xmax/ymin/ymax, geom)")
    parser.add_argument("--bbox", type=float, nargs=4, default=[4.85, 52.34, 4.95, 52.40],
                        metavar=("WEST", "SOUTH", "EAST", "NORTH"), help="default: central Amsterdam")
    parser.add_argument("--pyodide", default=None, help="Pyodide version (default: latest on npm)")
    args = parser.parse_args()
    file = args.file.resolve()

    from playwright.sync_api import sync_playwright

    version = args.pyodide or latest_pyodide()
    pyodide_url = f"https://cdn.jsdelivr.net/pyodide/v{version}/full/"
    root = file.parent  # served as is; the page is answered from memory below

    class Handler(PagesLikeHandler):
        def do_GET(self) -> None:
            if self.path in ("/", "/index.html"):
                body = PAGE.format(pyodide_url=pyodide_url).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            super().do_GET()

    server = start(root, 0, Handler)
    host = f"127.0.0.1:{server.server_address[1]}"
    code = (CODE.replace("__HOST__", host).replace("__FILE__", file.name)
            .replace("__BBOX__", repr(tuple(args.bbox))))
    print(f"Pyodide {version}; {file.name}: {file.stat().st_size:,} bytes")

    failed = []

    def on_console(msg) -> None:
        try:
            record = json.loads(msg.text)
        except ValueError:
            return
        if isinstance(record, dict) and "stage" in record:
            failed.extend([] if record["ok"] else [record["stage"]])
            print(f"  [{'ok' if record['ok'] else 'FAIL':4s}] {record['stage']}: {record['detail']}"
                  f"  (served so far: {SERVED['bytes']:,} B in {SERVED['requests']} ranges)", flush=True)

    with sync_playwright() as pw:
        launch = {"executable_path": os.environ["MAPSO_CHROME"]} if os.environ.get("MAPSO_CHROME") else {}
        browser = pw.chromium.launch(**launch)
        page = browser.new_page()
        page.on("console", on_console)
        page.goto(f"http://{host}/index.html")
        page.evaluate("""async ([url, code]) => {
            const pyodide = await loadPyodide({ indexURL: url });
            await pyodide.loadPackage(["micropip", "duckdb"]);
            await pyodide.pyimport("micropip").install("fsspec");
            await pyodide.runPythonAsync(code);
        }""", [pyodide_url, code])
        browser.close()
    server.shutdown()
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
