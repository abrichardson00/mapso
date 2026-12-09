"""
Export examples/15_wasm_tiles.py as a WebAssembly page and serve it: a mapso map running
entirely in the browser (Pyodide), from a tile set built here.

    uv run python scripts/export_wasm_demo.py            # build, export, serve, open
    uv run python scripts/export_wasm_demo.py --no-serve # just build into temp/wasm_demo/

Steps: build the mapso wheel and the notebook's tile set (Map.export_tiles - building
needs DuckDB's spatial extension, so it happens natively), stage them in the notebook's
public/ folder, run `marimo export html-wasm`, and serve the output over HTTP (a WASM
notebook can't be opened from file://).

The page reads the tile set with Map.add_tiles, which needs no spatial extension; see
mapso/map/sources/tileset.py. The first load downloads Pyodide and its packages from a
CDN (~100 MB, then cached by the browser).
"""

from __future__ import annotations

import argparse
import functools
import http.server
import logging
import shutil
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NOTEBOOK = ROOT / "examples" / "15_wasm_tiles.py"
OUT = ROOT / "temp" / "wasm_demo"
POINTS = 100_000


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args) -> None:
        pass


def build(out: Path) -> Path:
    stage, site = out / "stage", out / "site"
    shutil.rmtree(out, ignore_errors=True)
    public = stage / "public"
    public.mkdir(parents=True)

    print("building the mapso wheel ...", flush=True)
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(public)], cwd=ROOT, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wheels = list(public.glob("*.whl"))
    if [w.name for w in wheels] != ["duckdb_tile_server-0.1.0-py3-none-any.whl"]:
        # the notebook installs it by this name (a WASM page can't list a directory)
        raise SystemExit(f"unexpected wheel(s) {wheels}: update the name in {NOTEBOOK.name}")

    print(f"building the tile set ({POINTS:,} points) ...", flush=True)
    logging.getLogger("maplibre").setLevel(logging.ERROR)  # its "no module named shiny" noise
    from mapso.map import Map
    from mapso.synthetic import clustered_points

    builder = Map()
    builder.add_data("events", clustered_points(POINTS, clusters=8))
    builder.export_tiles("events", public / "tiles" / "events")

    shutil.copy(NOTEBOOK, stage / NOTEBOOK.name)
    print("exporting to WebAssembly ...", flush=True)
    # marimo's own output tells you to start `python -m http.server`: not needed, we serve below
    subprocess.run([sys.executable, "-m", "marimo", "export", "html-wasm", str(stage / NOTEBOOK.name),
                    "-o", str(site), "--mode", "run", "--no-show-code"], check=True,
                   stdout=subprocess.DEVNULL)
    if not (site / "public" / "tiles" / "events" / "tileset.json").exists():
        shutil.copytree(public, site / "public", dirs_exist_ok=True)
    return site


def serve(site: Path, port: int) -> None:
    handler = functools.partial(_QuietHandler, directory=str(site))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print(f"\nopen {url}  (Ctrl-C to stop; the first load takes a minute)", flush=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    webbrowser.open(url)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        server.shutdown()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1].strip())
    parser.add_argument("--no-serve", action="store_true", help="build only")
    parser.add_argument("--port", type=int, default=8088)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    site = build(args.out)
    print(f"built {site}")
    if not args.no_serve:
        serve(site, args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
