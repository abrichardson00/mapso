"""
Export the Jupyter example (examples/jupyter/earthquakes.ipynb) as a JupyterLite site:
JupyterLab with a Python kernel running in the reader's browser (Pyodide), no server.

    uv run python scripts/export_jupyterlite.py            # export, serve, open
    uv run python scripts/export_jupyterlite.py --no-serve # into temp/jupyterlite/site
    uv run python scripts/build_docs.py                    # the docs, which include it

What the export holds (docs/jupyterlite/ in the docs build, gitignored):

- JupyterLite itself (`jupyter lite build`), with the frontend extensions of the build
  environment: anywidget's and ipywidgets', which the map and its controls need. The
  build runs in its OWN environment (`uvx`: JupyterLite at JUPYTERLITE_VERSION, plus
  anywidget and ipywidgets at uv.lock's versions, and jupyter-server), not the project's: installing
  jupyterlite-pyodide-kernel into .venv also installs a JupyterLab extension that works
  only inside JupyterLite, and a local `jupyter lab` then fails to load it (a console
  error on every start);
- the notebook, as the site's only file (`files/earthquakes.ipynb`). Its first cell
  installs, under `WASM`, mapso and fsspec with piplite; piplite resolves mapso's
  dependencies like pip would: compiled ones from Pyodide's CDN, pure-Python ones from
  PyPI (maplibre, pypalettes, anywidget, ...);
- `pypi/`: mapso's wheel (built here), since mapso isn't on PyPI yet. Once it is, the
  wheel and `--piplite-wheels` can go, and the notebook's install line stays the same;
- `tiles/quakes/`: the tile set (Map.export_tiles of the committed catalogue), which the
  notebook range-reads from the site. The host must answer Range requests (GitHub Pages
  and scripts/serve_site.py do).

The page to open is `notebooks/index.html?path=earthquakes.ipynb` (the single-notebook
interface; `lab/` is the full JupyterLab).
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from export_wasm_demo import build_wheel  # noqa: E402
from serve_site import free_port, serve_forever  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
NOTEBOOK = ROOT / "examples" / "jupyter" / "earthquakes.ipynb"
OUT = ROOT / "temp" / "jupyterlite"
CATALOGUE = ROOT / "data" / "california_earthquakes.parquet"
# the page the docs embed, relative to the export
PAGE = "notebooks/index.html?path=earthquakes.ipynb"
# jupyterlite-core and jupyterlite-pyodide-kernel (released together). 0.8.8's kernel is
# Pyodide 314.0.8, the version mapso's WASM support is verified on: check the Pyodide
# version before moving this.
JUPYTERLITE_VERSION = "0.8.8"
LITE_CONFIG = {
    "jupyter-config-data": {
        "appName": "mapso",
    },
}


def locked_version(name: str) -> str:
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    return next(p["version"] for p in lock["package"] if p["name"] == name)


def build_tiles(target: Path) -> None:
    """The notebook's tile set, built natively (spatial is needed to build, not to read)."""
    from mapso.map import Map

    logging.getLogger("maplibre").setLevel(logging.ERROR)
    shutil.rmtree(target, ignore_errors=True)
    builder = Map()
    builder.add_data("quakes", str(CATALOGUE))
    builder.export_tiles("quakes", target)


def export_jupyterlite(out: Path, work: Path | None = None) -> Path:
    """Export the JupyterLite site into `out` (replaced)."""
    out = out.resolve()  # the build runs in `work`
    work = work or OUT / "stage"
    shutil.rmtree(work, ignore_errors=True)
    lite_dir, contents = work / "lite", work / "contents"
    lite_dir.mkdir(parents=True)
    contents.mkdir()
    (lite_dir / "jupyter-lite.json").write_text(json.dumps(LITE_CONFIG, indent=2))
    shutil.copy(NOTEBOOK, contents / NOTEBOOK.name)
    print("jupyterlite: building the mapso wheel ...", flush=True)
    wheel = build_wheel(work / "wheel")
    shutil.rmtree(out, ignore_errors=True)
    print("jupyterlite: building the site ...", flush=True)
    # the frontend extensions come from this environment's share/jupyter (see the docstring)
    env = ["uvx", "--from", f"jupyterlite-core=={JUPYTERLITE_VERSION}",
           "--with", f"jupyterlite-pyodide-kernel=={JUPYTERLITE_VERSION}",
           "--with", f"anywidget=={locked_version('anywidget')}",
           "--with", f"ipywidgets=={locked_version('ipywidgets')}",
           "--with", "jupyter-server"]  # jupyter lite build needs it to add contents
    subprocess.run([*env, "jupyter-lite", "build", "--lite-dir", str(lite_dir),
                    "--contents", str(contents), "--output-dir", str(out),
                    "--piplite-wheels", str(wheel)],
                   check=True, cwd=work, stdout=subprocess.DEVNULL)
    print("jupyterlite: building its tile set ...", flush=True)
    build_tiles(out / "tiles" / "quakes")
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("--no-serve", action="store_true", help="export only")
    parser.add_argument("--port", type=int, default=8091, help="default 8091, or a free one if taken")
    parser.add_argument("--out", type=Path, default=OUT / "site")
    args = parser.parse_args()
    export_jupyterlite(args.out)
    print(f"exported {args.out}/ (open {PAGE})")
    if not args.no_serve:
        serve_forever(args.out, free_port(args.port), PAGE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
