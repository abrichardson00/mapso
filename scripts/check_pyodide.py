"""
Run mapso inside Pyodide (headless Chromium) and report how far it gets.

    uv run --with playwright python scripts/check_pyodide.py [--pyodide 314.0.8]
    uv run python scripts/check_pyodide.py --serve     # the same, as a page in your browser

What it does: builds the mapso wheel, serves it on localhost, opens a blank page that
boots Pyodide from the jsDelivr CDN, installs mapso's dependencies (Pyodide's own builds
of duckdb / polars / pyarrow / shapely / ..., pure-Python ones via micropip) and the wheel
(without its pinned dependency list: marimo-studio[deno] and friends do not exist for
Pyodide and are not needed by the map), then runs a staged smoke test, printing one line
per stage:

  1. import mapso
  2. DuckDB in Pyodide: version, extension platform, the core geometry functions
  3. a tile set built natively (Map.export_tiles), read with Map.add_tiles from a URL - no
     spatial extension needed, so this is what works in WASM today; its files are read
     with HTTP range requests (map/range_fs.py), not downloaded whole
  4. a dynamic source (add_dynamic_data / set_data): shapely in place of spatial
  5. the spatial extension: INSTALL/LOAD - the blocker for building in WASM
  6. Map() + add_data + a vector tile (render="mvt") - only once 5 passes

So when DuckDB publishes `wasm_eh_pyodide` builds of spatial (scripts/
check_wasm_extensions.sh reports that), this is the script that shows whether mapso
then works in WASM end to end - nothing in mapso needs switching: the vector-tile path
goes over the widget comm, which in a Pyodide kernel is in-process.

Browser: Playwright's Chromium (`uv run --with playwright playwright install chromium`),
or MAPSO_CHROME=<path to a chrome binary>.
"""

from __future__ import annotations

import argparse
import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# Pyodide's own builds (loadPackage): compiled packages micropip cannot fetch from PyPI
PYODIDE_PACKAGES = ["micropip", "duckdb", "numpy", "pandas", "polars", "pyarrow", "shapely",
                    "matplotlib", "pydantic", "jinja2", "geopandas", "traitlets", "ipython"]
# pure-Python dependencies, from PyPI (versions as pyproject pins them)
# (fsspec: TileSetSource range-reads a URL tile set through it - map/range_fs.py)
PYPI_PACKAGES = ["anywidget==0.9.19", "maplibre==0.3.5", "pypalettes", "fsspec"]

PAGE = """<!doctype html><html><body><script src="{pyodide_url}pyodide.js"></script></body></html>"""

# boots Pyodide, installs the packages and the wheel, runs `code` (shared by both modes)
BOOT = """async ([pyodideUrl, packages, pypi, wheelUrl, code]) => {
    const pyodide = await loadPyodide({ indexURL: pyodideUrl });
    await pyodide.loadPackage(packages, { messageCallback: () => {} });
    const micropip = pyodide.pyimport("micropip");
    await micropip.install(pypi);
    await micropip.install.callKwargs(wheelUrl, { deps: false });
    await pyodide.runPythonAsync(code);
    return pyodide;
}"""

# --serve: the same check as a page in your own browser, plus a box to run Python in it
SERVE_PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>mapso in Pyodide</title>
<style>
  body {{ font: 14px system-ui, sans-serif; max-width: 960px; margin: 2em auto; padding: 0 1em; }}
  .stage {{ margin: .4em 0; white-space: pre-wrap; font-family: ui-monospace, monospace; font-size: 12px; }}
  .ok {{ color: #1a7f37; }} .fail {{ color: #cf222e; }}
  textarea {{ width: 100%; height: 8em; font-family: ui-monospace, monospace; }}
  pre {{ background: #f6f8fa; padding: 1em; white-space: pre-wrap; }}
</style></head><body>
<h1>mapso in Pyodide {version}</h1>
<p id="status">Loading Pyodide and packages (about 100 MB on first load)...</p>
<div id="stages"></div>
<h2>Python in this page</h2>
<p>Runs in the same Pyodide, with mapso and DuckDB installed. For example
<code>import duckdb; duckdb.sql("PRAGMA platform").fetchall()</code></p>
<textarea id="code">import duckdb
duckdb.sql("SELECT DISTINCT function_name FROM duckdb_functions() WHERE starts_with(lower(function_name), 'st_')").fetchall()</textarea>
<button id="run" disabled>Run</button>
<pre id="out"></pre>
<script src="{pyodide_url}pyodide.js"></script>
<script>
  const stages = document.getElementById("stages");
  const log = console.log;
  console.log = (...args) => {{
    log(...args);
    try {{
      const r = JSON.parse(args[0]);
      if (r.stage) {{
        const div = document.createElement("div");
        div.className = "stage " + (r.ok ? "ok" : "fail");
        div.textContent = (r.ok ? "[ok]   " : "[FAIL] ") + r.stage + (r.detail ? ": " + r.detail : "");
        stages.appendChild(div);
      }}
    }} catch (e) {{}}
  }};
  ({boot})({args}).then((pyodide) => {{
    document.getElementById("status").textContent = "Done.";
    const run = document.getElementById("run");
    run.disabled = false;
    run.onclick = async () => {{
      const out = document.getElementById("out");
      try {{ out.textContent = String(await pyodide.runPythonAsync(document.getElementById("code").value)); }}
      catch (e) {{ out.textContent = String(e); }}
    }};
  }}, (err) => {{ document.getElementById("status").textContent = "Failed: " + err; }});
</script></body></html>"""

# runs inside Pyodide; prints JSON lines {"stage", "ok", "detail"}
SMOKE_TEST = r"""
import json, traceback
def report(stage, ok, detail=""):
    print(json.dumps({"stage": stage, "ok": ok, "detail": str(detail)[:2000]}))

try:
    import mapso
    from mapso.map import Map  # noqa: F401
    report("import mapso", True)
except Exception:
    report("import mapso", False, traceback.format_exc())

import duckdb
con = duckdb.connect()
platform = con.execute("PRAGMA platform").fetchone()[0]
geo = sorted({r[0] for r in con.execute(
    "SELECT function_name FROM duckdb_functions() WHERE function_name ILIKE 'st\\_%' ESCAPE '\\'"
).fetchall()})
loaded = [r[0] for r in con.execute("SELECT extension_name FROM duckdb_extensions() WHERE loaded").fetchall()]
report("duckdb", True, f"duckdb {duckdb.__version__}, platform {platform}, loaded {loaded}, "
                       f"core geometry functions {geo}")

# a tile set built natively (Map.export_tiles) and read here: needs no spatial extension
try:
    from mapso.map import Map
    m = Map()
    m.add_tiles("pts", "__TILES_URL__", selected_by="bounds")
    m.add_layer("pts", "circle")
    m.add_filter("pts", "category", filter_type="multiselect")
    m.show()
    n = sum(f["properties"]["n_geoms_aggregated"] for f in m.sources["pts"].data_geojson["features"])
    lng, lat = m.sources["pts"].data_centroid_geojson["features"][0]["geometry"]["coordinates"]
    view = {"_sw": {"lng": lng - 10, "lat": lat - 10}, "_ne": {"lng": lng + 10, "lat": lat + 10}}
    m._handle_update({"type": "change", "name": "view_state", "new": {"zoom": 5, "bounds": view}})
    in_view = m.get_data_in_bounds("pts").aggregate("count(*)").fetchone()[0]
    spatial_used = m.duckdb_con.execute(
        "SELECT loaded FROM duckdb_extensions() WHERE extension_name = 'spatial'").fetchone()[0]
    src = m.sources["pts"]
    fetched = src._range_fs.stats if src._range_fs is not None else None
    report("tile set (no spatial)", n == __TILES_N__ and not spatial_used and src._remote_mode == "range",
           f"render={m.render}, world view counts {n} of __TILES_N__ points, "
           f"{in_view} rows in a 20-degree viewport, spatial loaded: {spatial_used}, "
           f"read: {src._remote_mode} {fetched}")
except Exception:
    report("tile set (no spatial)", False, traceback.format_exc())

# a dynamic source: set_data runs on shapely + core GEOMETRY here (shapely_geometry.py)
try:
    import polars as pl
    from mapso.map import Map
    m = Map()
    m.add_dynamic_data("d", selected_by="click")
    m.add_layer("d", "line")
    m.show()
    m.set_data("d", pl.DataFrame({"geometry": ["LINESTRING (0 0, 1 1)", "LINESTRING (1 1, 2 0)"],
                                  "v": [1, 2]}))
    n = len(m.sources["d"].data_geojson["features"])
    m._handle_update({"type": "change", "name": "clicked", "new": {"lng": 0.5, "lat": 0.5}})
    m.current_zoom = 8
    picked = m.get_clicked_data("d").pl()["v"].to_list()
    report("dynamic source (no spatial)", n == 2 and picked == [1] and not m.sources["d"].spatial,
           f"{n} features set, a click picks {picked}, spatial path: {m.sources['d'].spatial}")
except Exception:
    report("dynamic source (no spatial)", False, traceback.format_exc())

spatial = False
try:
    con.execute("INSTALL spatial")
    con.execute("LOAD spatial")
    con.execute("SELECT ST_AsMVT(t, 'l') FROM (SELECT ST_Point(0, 0) AS geom) t").fetchone()
    spatial = True
    report("spatial extension", True, "INSTALL/LOAD spatial + ST_AsMVT work")
except Exception as err:
    report("spatial extension", False, err)

if spatial:
    try:
        from mapso.map import Map
        from mapso.synthetic import clustered_points
        m = Map(render="mvt")
        m.add_data("pts", clustered_points(2000))
        m.add_layer("pts", "circle")
        m.show()
        tile = m._serve_tile("pts_tiles", 0, 0, 0)
        report("map + vector tile", True, f"z0 tile: {len(tile)} bytes")
    except Exception:
        report("map + vector tile", False, traceback.format_exc())
else:
    # until then, add_data must say why it can't run rather than fail on a download
    try:
        from mapso.map import Map
        from mapso.synthetic import clustered_points
        Map().add_data("pts", clustered_points(100))
        report("map + vector tile", False, "add_data ran without spatial?")
    except RuntimeError as err:
        report("map + vector tile", False, f"skipped: add_data says: {err}")
"""


TILESET_POINTS = 20_000


def build_tileset(out: Path) -> Path:
    """A small tile set, built natively (with spatial) for the WASM side to read."""
    from mapso.map import Map
    from mapso.synthetic import clustered_points

    m = Map()
    m.add_data("pts", clustered_points(TILESET_POINTS))
    return Path(m.export_tiles("pts", out / "tiles" / "pts"))


def smoke_test(base: str) -> str:
    return (SMOKE_TEST.replace("__TILES_URL__", f"{base}/tiles/pts")
            .replace("__TILES_N__", str(TILESET_POINTS)))


def latest_pyodide() -> str:
    import urllib.request
    with urllib.request.urlopen("https://data.jsdelivr.com/v1/package/npm/pyodide") as r:
        return json.load(r)["tags"]["latest"]


def build_wheel(out: Path) -> Path:
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(out)], cwd=ROOT, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return next(out.glob("*.whl"))


def serve(directory: Path) -> tuple[http.server.ThreadingHTTPServer, int]:
    """Serve `directory` like GitHub Pages (CORS + Range requests, which the tile set's
    range reads need)."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from serve_site import start

    server = start(directory)
    return server, server.server_address[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--pyodide", default=None, help="Pyodide version (default: latest on npm)")
    parser.add_argument("--serve", action="store_true",
                        help="open the check as a page in your own browser instead (no Playwright)")
    args = parser.parse_args()
    version = args.pyodide or latest_pyodide()
    pyodide_url = f"https://cdn.jsdelivr.net/pyodide/v{version}/full/"
    if args.serve:
        return serve_page(version, pyodide_url)

    from playwright.sync_api import sync_playwright

    with tempfile.TemporaryDirectory(prefix="mapso_pyodide_") as tmp:
        tmp = Path(tmp)
        wheel = build_wheel(tmp)
        build_tileset(tmp)
        (tmp / "index.html").write_text(PAGE.format(pyodide_url=pyodide_url))
        server, port = serve(tmp)
        base = f"http://127.0.0.1:{port}"
        print(f"Pyodide {version}, wheel {wheel.name}")

        results = []
        with sync_playwright() as pw:
            launch = {"executable_path": os.environ["MAPSO_CHROME"]} if os.environ.get("MAPSO_CHROME") else {}
            browser = pw.chromium.launch(**launch)
            page = browser.new_page()
            page.on("console", lambda msg: _collect(msg.text, results))
            page.goto(f"{base}/index.html")
            page.evaluate(
                f"async (args) => {{ await ({BOOT})(args); }}",
                # (Pyodide + its packages are ~100 MB from the CDN on a cold cache)
                [pyodide_url, PYODIDE_PACKAGES, PYPI_PACKAGES, f"{base}/{wheel.name}", smoke_test(base)],
            )
            browser.close()
        server.shutdown()

    for r in results:
        print(f"  [{'ok' if r['ok'] else 'FAIL':4s}] {r['stage']}: {r['detail']}")
    return 0 if results and all(r["ok"] for r in results) else 1


def serve_page(version: str, pyodide_url: str) -> int:
    """Serve the check as a page and open it in the default browser; Ctrl-C to stop."""
    import webbrowser

    with tempfile.TemporaryDirectory(prefix="mapso_pyodide_") as tmp:
        tmp = Path(tmp)
        wheel = build_wheel(tmp)
        build_tileset(tmp)
        server, port = serve(tmp)
        base = f"http://127.0.0.1:{port}"
        boot_args = json.dumps([pyodide_url, PYODIDE_PACKAGES, PYPI_PACKAGES, f"{base}/{wheel.name}", smoke_test(base)])
        (tmp / "index.html").write_text(SERVE_PAGE.format(
            version=version, pyodide_url=pyodide_url, boot=BOOT, args=boot_args))
        print(f"mapso in Pyodide {version}: {base}/index.html  (Ctrl-C to stop)")
        webbrowser.open(f"{base}/index.html")
        try:
            threading.Event().wait()
        except KeyboardInterrupt:
            pass
        server.shutdown()
    return 0


def _collect(text: str, results: list) -> None:
    try:
        record = json.loads(text)
    except ValueError:
        return
    if isinstance(record, dict) and "stage" in record:
        results.append(record)


if __name__ == "__main__":
    sys.exit(main())
