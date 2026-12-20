"""
Export mapso's WASM demo notebooks as static WebAssembly pages: a mapso map running
entirely in the browser (Pyodide), from a tile set built here.

    uv run python scripts/export_wasm_demo.py            # export 08_earthquakes, serve, open
    uv run python scripts/export_wasm_demo.py --no-serve # just export into temp/wasm_demo/
    uv run python scripts/build_docs.py                  # the docs site, which includes them

Each demo in DEMOS is exported with `marimo export html-wasm` and, if it has one, as its
marimo-studio view. Studio runs the notebook from a data: URL, so the export writes the
view's absolute URL into the notebook's `PUBLIC_URL = None` line, and the host must send
CORS headers.
"""

from __future__ import annotations

import argparse
import logging
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from serve_site import free_port, serve_forever  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
EXAMPLES = ROOT / "examples"
OUT = ROOT / "temp" / "wasm_demo"
# the staged notebook gets the name of the wheel just built (a WASM page can't list a dir)
WHEEL_NAME = re.compile(r"mapso-[^\s\"'/]+-py3-none-any\.whl")
# files `marimo export html-wasm` writes that a published page doesn't need
UNPUBLISHED = ["CLAUDE.md"]
# the line a Studio export rewrites (see the module docstring)
PUBLIC_URL_LINE = "    PUBLIC_URL = None\n"


def _earthquakes(public: Path) -> None:
    """08's map: the tile set of the committed catalogue."""
    from mapso.map import Map

    catalogue = ROOT / "data" / "california_earthquakes.parquet"
    builder = Map()
    builder.add_data("quakes", str(catalogue))
    builder.export_tiles("quakes", public / "tiles" / "quakes")


def _remote_data(public: Path) -> None:
    """Nothing to build: the notebook reads its data from a git repository over HTTP."""


@dataclass(frozen=True)
class Demo:
    notebook: str  # file name in examples/
    prepare: Callable[[Path], None]  # builds the tile sets the notebook reads into public/
    title: str
    studio_view: str | None = None  # a view in examples/studio/{notebook stem}/, if any


DEMOS = {
    "08_earthquakes": Demo("08_earthquakes.py", _earthquakes,
                           "64k California earthquakes: filter, select, compare",
                           studio_view="dashboard"),
    "17_vessel_trajectories": Demo("17_vessel_trajectories.py", _remote_data,
                              "Click a vessel, follow its day: AIS over HTTP, dynamic layers",
                              studio_view="dashboard"),
}


def build_wheel(out: Path) -> Path:
    """The mapso wheel, built into `out` (shared by every demo of one export run)."""
    out.mkdir(parents=True, exist_ok=True)
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(out)], cwd=ROOT, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wheels = sorted(out.glob("*.whl"))
    if len(wheels) != 1:
        raise SystemExit(f"expected one wheel in {out}, found {wheels}")
    return wheels[0]


def with_wheel(source: str, wheel_name: str) -> str:
    """The notebook `source` installing the wheel `wheel_name` (see WHEEL_NAME)."""
    if len(WHEEL_NAME.findall(source)) != 1:
        raise SystemExit("the notebook needs exactly one mapso-{version}-py3-none-any.whl "
                         "to install (see examples/08_earthquakes.py)")
    return WHEEL_NAME.sub(wheel_name, source)


def stage_demo(name: str, work: Path, wheel: Path) -> Path:
    """Stage demo `name` (notebook, Studio views, public/) in `work/{name}/` and return it."""
    demo = DEMOS[name]
    stage = work / name
    shutil.rmtree(stage, ignore_errors=True)
    public = stage / "public"
    public.mkdir(parents=True)
    shutil.copy(wheel, public / wheel.name)
    print(f"{name}: building its tile sets ...", flush=True)
    logging.getLogger("maplibre").setLevel(logging.ERROR)  # its "no module named shiny" noise
    demo.prepare(public)
    (stage / demo.notebook).write_text(with_wheel((EXAMPLES / demo.notebook).read_text(), wheel.name))
    views = EXAMPLES / "studio" / Path(demo.notebook).stem
    if views.is_dir():
        shutil.copytree(views, stage / "studio" / views.name, ignore=shutil.ignore_patterns(".locks"))
    return stage


def _marimo_export(notebook: Path, site: Path, mode: str) -> None:
    shutil.rmtree(site, ignore_errors=True)
    args = ["--mode", mode] + (["--show-code"] if mode == "run" else [])
    # stdout dropped: marimo suggests `python -m http.server`, not needed here
    subprocess.run([sys.executable, "-m", "marimo", "export", "html-wasm", str(notebook),
                    "-o", str(site), *args], check=True, stdout=subprocess.DEVNULL)
    for extra in UNPUBLISHED:
        (site / extra).unlink(missing_ok=True)


def export_html_wasm(name: str, stage: Path, site: Path, site_url: str | None = None) -> Path:
    """`marimo export html-wasm` of a staged demo into `site` (replaced): read-only (run
    mode, code shown), with an editable copy (edit mode) in `site/edit/`.

    Run mode because the page is embedded in the docs and edit mode's editor costs ~400 MB
    more of tab memory (3.75 GB against 3.33 GB measured for 08), which phones lack. With
    `site_url` (the absolute URL `site` is served at, ending in /) the editable copy reads
    the run page's public/ instead of carrying its own (08's tile set is ~29 MB).
    """
    notebook = stage / DEMOS[name].notebook
    print(f"{name}: exporting the notebook to WebAssembly ...", flush=True)
    # same file name (the page shows it), in a folder of its own: only this copy links
    # to the editable one
    run_notebook = stage / "run" / notebook.name
    run_notebook.parent.mkdir(exist_ok=True)
    run_notebook.write_text(with_edit_link(notebook.read_text()))
    _marimo_export(run_notebook, site, "run")
    if not any((site / "public").glob("*.whl")):
        shutil.copytree(stage / "public", site / "public", dirs_exist_ok=True)

    print(f"{name}: exporting its editable copy ...", flush=True)
    edit = site / "edit"
    source = notebook.read_text()
    if site_url is not None:
        # same file name (the editor shows it), in a folder with no public/ to copy
        edit_notebook = stage / "edit" / notebook.name
        edit_notebook.parent.mkdir(exist_ok=True)
        edit_notebook.write_text(with_public_url(source, f"{site_url}public"))
    else:
        edit_notebook = notebook
    _marimo_export(edit_notebook, edit, "edit")
    if site_url is not None:
        shutil.rmtree(edit / "public", ignore_errors=True)
    elif not any((edit / "public").glob("*.whl")):
        shutil.copytree(stage / "public", edit / "public", dirs_exist_ok=True)
    run_on_open(edit / "index.html")
    return site


# the intro cell's markdown, up to and including its title line
INTRO_TITLE = re.compile(r'(def intro\(mo\):\n    mo\.md\("""\n    # [^\n]*\n)')
EDIT_LINK = "\n    _Read-only: [open an editable copy](edit/) to change the code._\n"


def with_edit_link(source: str) -> str:
    """The notebook `source` with a link to `edit/` under its intro's title. Written into
    the run export's copy only: marimo's Pyodide kernel reports edit mode on both pages,
    so a cell can't tell them apart."""
    if len(INTRO_TITLE.findall(source)) != 1:
        raise SystemExit("the notebook needs an `intro(mo)` cell whose markdown starts with "
                         "a `# title` line, for the edit link (see examples/08_earthquakes.py)")
    return INTRO_TITLE.sub(lambda m: m.group(1) + EDIT_LINK, source)


def run_on_open(page: Path) -> None:
    """Make an edit-mode page run its cells when it opens (the exported default doesn't)."""
    html = page.read_text()
    off = '"auto_instantiate": false'
    if html.count(off) != 1:
        raise SystemExit(f"{page}: expected one {off} in the page's marimo config")
    page.write_text(html.replace(off, '"auto_instantiate": true'))


def with_public_url(source: str, url: str) -> str:
    """The notebook `source` with its `PUBLIC_URL = None` line set to `url`."""
    if source.count(PUBLIC_URL_LINE) != 1:
        raise SystemExit(f"the notebook needs exactly one {PUBLIC_URL_LINE.strip()!r} line "
                         "for a Studio export to set (see examples/08_earthquakes.py)")
    return source.replace(PUBLIC_URL_LINE, f"    PUBLIC_URL = {url!r}\n")


def export_studio_view(name: str, stage: Path, site: Path, site_url: str) -> Path:
    """`marimo-studio view export --runtime wasm` of a staged demo's view into `site`
    (replaced), which will be served at `site_url` (absolute, ending in /)."""
    demo = DEMOS[name]
    notebook = stage / demo.notebook
    notebook.write_text(with_public_url(notebook.read_text(), f"{site_url}public"))
    print(f"{name}: exporting the Studio view {demo.studio_view!r} to WebAssembly ...", flush=True)
    site.parent.mkdir(parents=True, exist_ok=True)
    studio = Path(sys.executable).parent / "marimo-studio"
    subprocess.run([str(studio), "view", "export", demo.studio_view, "--target", str(notebook),
                    "--runtime", "wasm", "-o", str(site), "--force"], check=True,
                   stdout=subprocess.DEVNULL)
    return site


def export_demos(html_out: Path, studio_out: Path | None = None, studio_url: str | None = None,
                 names: list[str] | None = None, work: Path | None = None,
                 html_url: str | None = None) -> None:
    """Export demos (default: all) into `html_out/{name}/` (served at `html_url` +
    `{name}/`, if given), and their Studio views into `studio_out/{name}/`, served at
    `studio_url` + `{name}/`."""
    if studio_out is not None and not (studio_url or "").endswith("/"):
        raise ValueError(f"studio_url must be an absolute URL ending in '/', not {studio_url!r}")
    if html_url is not None and not html_url.endswith("/"):
        raise ValueError(f"html_url must be an absolute URL ending in '/', not {html_url!r}")
    work = work or OUT / "stage"
    shutil.rmtree(work, ignore_errors=True)
    print("building the mapso wheel ...", flush=True)
    wheel = build_wheel(work / "wheel")
    for name in names or list(DEMOS):
        stage = stage_demo(name, work, wheel)
        export_html_wasm(name, stage, html_out / name,
                         f"{html_url}{name}/" if html_url is not None else None)
        if studio_out is not None and DEMOS[name].studio_view:
            export_studio_view(name, stage, studio_out / name, f"{studio_url}{name}/")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1].strip())
    parser.add_argument("demo", nargs="?", default="08_earthquakes", choices=sorted(DEMOS))
    parser.add_argument("--no-serve", action="store_true", help="export only")
    parser.add_argument("--port", type=int, default=8088, help="default 8088, or a free one if taken")
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    # the Studio view's URL is baked in, so the port is chosen before exporting
    port = free_port(args.port)
    site = args.out / "site"
    shutil.rmtree(site, ignore_errors=True)
    export_demos(site / "demos", site / "studio", f"http://127.0.0.1:{port}/studio/",
                 [args.demo], work=args.out / "stage", html_url=f"http://127.0.0.1:{port}/demos/")
    print(f"exported {site}/demos/{args.demo}/ and {site}/studio/{args.demo}/")
    if not args.no_serve:
        serve_forever(site, port, f"demos/{args.demo}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
