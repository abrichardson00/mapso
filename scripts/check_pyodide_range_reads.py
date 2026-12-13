"""
Can Pyodide's DuckDB read a parquet file over HTTP RANGE requests - fetching only the
footer and the row groups a viewport needs, instead of the whole file?

    uv run --with playwright python scripts/check_pyodide_range_reads.py temp/roads/z12.parquet
    uv run --with playwright python scripts/check_pyodide_range_reads.py FILE --bbox 4.85 52.34 4.95 52.40

Why it matters: a tile set read from a URL in WASM (TileSetSource) downloads each file
whole, into Pyodide's in-memory filesystem, because Pyodide's DuckDB has no httpfs. That
caps a WASM demo at small pyramids. This script serves FILE from a Range-capable local
server, boots Pyodide in headless Chromium, registers mapso's fsspec filesystem whose reads
are synchronous XHR range requests (src/mapso/map/range_fs.py, `con.register_filesystem` -
the one TileSetSource uses for a URL tile set in Pyodide), and runs a metadata count and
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
- Since then the build writes Hilbert order in 10k-row groups (config.
  PARQUET_ROW_GROUP_SIZE): the same Amsterdam viewport over z12 fetches ~8 MB, and the
  range filesystem's block cache serves a repeated read without a request.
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
import json, sys, time, types
import duckdb

# mapso's range filesystem (src/mapso/map/range_fs.py), loaded from its source: it imports
# nothing from mapso, so this page needs neither the wheel nor mapso's dependencies
range_fs = types.ModuleType("range_fs")
exec(__RANGE_FS_SOURCE__, range_fs.__dict__)


def report(stage, ok, detail=""):
    print(json.dumps({"stage": stage, "ok": ok, "detail": str(detail)[:600]}))


con = duckdb.connect()
report("duckdb", True, duckdb.__version__)
try:
    fs = range_fs.register_range_fs(con)  # an XHR transport in Pyodide
    report("register_filesystem", True)
except Exception as err:
    report("register_filesystem", False, repr(err))

url = range_fs.range_url("http://__HOST__/__FILE__")
west, south, east, north = __BBOX__
viewport = f"""
    SELECT count(*), sum(octet_length(ST_AsWKB(geom))) FROM read_parquet('{url}')
    WHERE xmin <= {east} AND xmax >= {west} AND ymin <= {north} AND ymax >= {south}"""
for label, sql in [
    ("count (footer only)", f"SELECT count(*) FROM read_parquet('{url}')"),
    ("viewport rows + geometry", viewport),
    ("the same viewport again (block cache)", viewport),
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
    range_fs_source = (Path(__file__).resolve().parents[1] / "src/mapso/map/range_fs.py").read_text()
    code = (CODE.replace("__RANGE_FS_SOURCE__", repr(range_fs_source))
            .replace("__HOST__", host).replace("__FILE__", file.name)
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
