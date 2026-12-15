"""
Export the Shiny example (examples/shiny/app.py) as a shinylive site: Shiny for
Python running in the reader's browser (Pyodide), no server.

    uv run python scripts/export_shinylive.py            # export, serve, open
    uv run python scripts/export_shinylive.py --no-serve # into temp/shinylive/
    uv run python scripts/build_docs.py                               # the docs, which include it

The app's page bundles app.py, requirements.txt and a copy of mapso's source (it is not
on PyPI yet), and range-reads a tile set built here, so the host must answer Range
requests. shinylive downloads its runtime on first use (~360 MB, cached).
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
