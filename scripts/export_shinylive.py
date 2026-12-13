"""
Export the Shiny example (examples/shiny/app.py) as a shinylive site: Shiny for
Python running in the reader's browser (Pyodide), no server.

    uv run --extra docs python scripts/export_shinylive.py            # export, serve, open
    uv run --extra docs python scripts/export_shinylive.py --no-serve # into temp/shinylive/
    uv run python scripts/build_docs.py                               # the docs, which include it

What the export holds (docs/shinylive/ in the docs build, gitignored):

- `shinylive/` + `shinylive-sw.js`: shinylive's runtime (Pyodide and its packages);
- `earthquakes/`: the app's page. Its files (app.py, requirements.txt and a COPY of the
  mapso package source) are bundled into app.json. mapso is copied, not installed from
  its wheel: it isn't on PyPI yet, a shinylive requirements.txt can't name a wheel by a
  relative URL, and the wheel pins anywidget 0.9 where shinylive ships 0.11 (the widget
  works with both). Its dependencies are in requirements.txt: shinylive's own Pyodide
  packages, and maplibre and pypalettes from PyPI when the page loads;
- `earthquakes/tiles/quakes/`: the tile set (Map.export_tiles of the committed catalogue),
  which the app range-reads from the site (Pyodide's DuckDB has no spatial extension to
  build one). The host must answer Range requests: GitHub Pages and scripts/serve_site.py
  do.

shinylive itself (the `shinylive` package, in the `docs` extra) downloads its runtime
assets on first use (~360 MB, cached in the user cache dir).
"""

from __future__ import annotations

import argparse
import logging
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from serve_site import free_port, serve_forever  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "examples" / "shiny"
OUT = ROOT / "temp" / "shinylive"
NAME = "earthquakes"  # the app's folder in the export (app.py resolves its tiles by it)
CATALOGUE = ROOT / "data" / "california_earthquakes.parquet"
def stage_app(stage: Path) -> Path:
    """The app folder shinylive bundles: app.py, requirements.txt, mapso's source."""
    shutil.rmtree(stage, ignore_errors=True)
    shutil.copytree(APP, stage, ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "src" / "mapso", stage / "mapso",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return stage


def build_tiles(target: Path) -> None:
    """The app's tile set, built natively (spatial is needed to build, not to read)."""
    from mapso.map import Map

    logging.getLogger("maplibre").setLevel(logging.ERROR)
    shutil.rmtree(target, ignore_errors=True)
    builder = Map()
    builder.add_data("quakes", str(CATALOGUE))
    builder.export_tiles("quakes", target)


def export_shinylive(out: Path, work: Path | None = None) -> Path:
    """Export the app into `out` (replaced): `out/{NAME}/` is the page."""
    work = work or OUT / "stage"
    stage = stage_app(work / NAME)
    shutil.rmtree(out, ignore_errors=True)
    print("shinylive: exporting the Shiny app ...", flush=True)
    shinylive = Path(sys.executable).parent / "shinylive"
    subprocess.run([str(shinylive), "export", str(stage), str(out), "--subdir", NAME],
                   check=True, stdout=subprocess.DEVNULL)
    print("shinylive: building its tile set ...", flush=True)
    build_tiles(out / NAME / "tiles" / "quakes")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("--no-serve", action="store_true", help="export only")
    parser.add_argument("--port", type=int, default=8089, help="default 8089, or a free one if taken")
    parser.add_argument("--out", type=Path, default=OUT / "site")
    args = parser.parse_args()
    export_shinylive(args.out)
    print(f"exported {args.out}/{NAME}/")
    if not args.no_serve:
        serve_forever(args.out, free_port(args.port), f"{NAME}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
