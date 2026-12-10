"""
Export mapso's WASM demo notebooks as static WebAssembly pages: a mapso map running
entirely in the browser (Pyodide), from a tile set built here.

    uv run python scripts/export_wasm_demo.py            # export 08_earthquakes, serve, open
    uv run python scripts/export_wasm_demo.py --no-serve # just export into temp/wasm_demo/
    uv run python scripts/build_docs.py                  # the docs site, which includes them

A demo is a notebook plus a `prepare` function that builds the tile sets it reads into its
`public/` folder, and optionally a marimo-studio view of it (see DEMOS). Each demo is
exported twice, both as self-contained static folders:

- `marimo export html-wasm`: the notebook as a page, small enough to embed in a docs page
  with an iframe.
- `marimo-studio view export --runtime wasm`: the Studio view (examples/studio/{notebook}/
  {view}/), a designed page of its own. Studio runs the notebook in a worker started from
  a data: URL, so the notebook can't find public/ relative to itself (notebook_location()
  is that data: URL): the export writes the absolute URL the view will be served at into
  the notebook's `PUBLIC_URL = None` line. The host must also send CORS headers (the
  worker's origin is opaque): GitHub Pages does, and so does scripts/serve_site.py.

Exporting needs the wheel and the tile sets (Map.export_tiles - building needs DuckDB's
spatial extension, so it happens natively), staged next to a copy of the notebook. The
page reads the tile set with Map.add_tiles, which needs no spatial extension (see
mapso/map/sources/tileset.py). The first load downloads Pyodide and its packages from a
CDN (~100 MB, then cached by the browser).
"""

from __future__ import annotations

import argparse
import logging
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
# the notebooks install the wheel by this exact name (a WASM page can't list a directory)
WHEEL = "duckdb_tile_server-0.1.0-py3-none-any.whl"
# files `marimo export html-wasm` writes that a published page doesn't need
# (CLAUDE.md is marimo's AI-assistant prompt, not ours)
UNPUBLISHED = ["CLAUDE.md"]
# the line a Studio export rewrites (see the module docstring)
PUBLIC_URL_LINE = "    PUBLIC_URL = None\n"
# the brand tokens, shared with the docs site and the Studio views
TOKENS = ROOT / "docs" / "stylesheets" / "tokens.css"
FONTS = ("https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700"
         "&family=JetBrains+Mono:wght@400;500&display=swap")
# Injected into an html-wasm export's <head>, so a notebook embedded in a docs page wears
# the site's theme and follows its light/dark choice like a Studio view does
# (examples/studio/08_earthquakes/dashboard/src/lib/theme.ts - same storage key, same
# rules; read-only here, the docs page around it has the toggle). The page lives at
# {site}/demos/{name}/, so the site root is two levels up.
THEME_SCRIPT = """(() => {
  const key = new URL("../../", location.href).pathname + ".__palette";
  const media = matchMedia("(prefers-color-scheme: dark)");
  const scheme = () => {
    try {
      const palette = JSON.parse(localStorage.getItem(key) || "null");
      if (palette?.color?.scheme === "slate") return "dark";
      if (palette?.color?.scheme === "default") return "light";
    } catch {}
    return media.matches ? "dark" : "light";
  };
  const apply = () => {
    const dark = scheme() === "dark", root = document.documentElement;
    root.classList.toggle("dark", dark);
    root.classList.toggle("dark-theme", dark);
    root.style.colorScheme = dark ? "dark" : "light";
  };
  apply();
  addEventListener("storage", (event) => { if (event.key === key) apply(); });
  media.addEventListener("change", apply);
})();"""
# marimo's tokens from the brand ones (as the Studio view's style.css does)
MARIMO_TOKENS = """html:root {
  --background: var(--brand-bg); --foreground: var(--brand-fg);
  --card: var(--brand-bg); --card-foreground: var(--brand-fg);
  --muted: var(--brand-bg-subtle); --muted-foreground: var(--brand-fg-muted);
  --border: var(--brand-border); --primary: var(--brand-accent);
  --text-font: var(--brand-font-text); --heading-font: var(--brand-font-text);
  --monospace-font: var(--brand-font-code);
}
body { background: var(--brand-bg); color: var(--brand-fg); }"""


def _earthquakes(public: Path) -> None:
    """08's map: the tile set of the committed catalogue, plus the catalogue itself (the
    notebook compares the selection with the whole of it)."""
    from mapso.map import Map

    catalogue = ROOT / "data" / "california_earthquakes.parquet"
    shutil.copyfile(catalogue, public / "earthquakes.parquet")
    builder = Map()
    builder.add_data("quakes", str(catalogue))
    builder.export_tiles("quakes", public / "tiles" / "quakes")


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
}


def build_wheel(out: Path) -> Path:
    """The mapso wheel, built into `out` (shared by every demo of one export run)."""
    out.mkdir(parents=True, exist_ok=True)
    subprocess.run(["uv", "build", "--wheel", "--out-dir", str(out)], cwd=ROOT, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    wheels = sorted(out.glob("*.whl"))
    if [w.name for w in wheels] != [WHEEL]:
        raise SystemExit(f"unexpected wheel(s) {wheels}: update WHEEL here and in the demo notebooks")
    return wheels[0]


def stage_demo(name: str, work: Path, wheel: Path) -> Path:
    """Stage demo `name` in `work/{name}/`: the notebook, its Studio views and its public/
    folder (the wheel + freshly built tile sets). Returns the stage directory."""
    demo = DEMOS[name]
    stage = work / name
    shutil.rmtree(stage, ignore_errors=True)
    public = stage / "public"
    public.mkdir(parents=True)
    shutil.copy(wheel, public / wheel.name)
    print(f"{name}: building its tile sets ...", flush=True)
    logging.getLogger("maplibre").setLevel(logging.ERROR)  # its "no module named shiny" noise
    demo.prepare(public)
    shutil.copy(EXAMPLES / demo.notebook, stage / demo.notebook)
    views = EXAMPLES / "studio" / Path(demo.notebook).stem
    if views.is_dir():
        # .locks is Studio's per-checkout state; it is recreated
        shutil.copytree(views, stage / "studio" / views.name, ignore=shutil.ignore_patterns(".locks"))
    return stage


def export_html_wasm(name: str, stage: Path, site: Path) -> Path:
    """`marimo export html-wasm` of a staged demo into `site` (replaced)."""
    notebook = stage / DEMOS[name].notebook
    print(f"{name}: exporting the notebook to WebAssembly ...", flush=True)
    shutil.rmtree(site, ignore_errors=True)
    # marimo's own output tells you to start `python -m http.server`: not needed here
    subprocess.run([sys.executable, "-m", "marimo", "export", "html-wasm", str(notebook),
                    "-o", str(site), "--mode", "run", "--no-show-code"], check=True,
                   stdout=subprocess.DEVNULL)
    if not (site / "public" / WHEEL).exists():
        shutil.copytree(stage / "public", site / "public", dirs_exist_ok=True)
    for extra in UNPUBLISHED:
        (site / extra).unlink(missing_ok=True)
    apply_theme(site / "index.html")
    return site


def apply_theme(page: Path) -> None:
    """Give an exported page the site's theme: fonts, tokens and the light/dark follower."""
    html = page.read_text()
    head = (f'<link rel="stylesheet" href="{FONTS.replace("&", "&amp;")}" />\n'
            f"<style>\n{TOKENS.read_text()}\n{MARIMO_TOKENS}\n</style>\n"
            f"<script>\n{THEME_SCRIPT}\n</script>\n")
    if html.count("</head>") != 1:
        raise SystemExit(f"{page}: expected one </head> to inject the theme before")
    page.write_text(html.replace("</head>", head + "</head>"))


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
    notebook.write_text(with_public_url((EXAMPLES / demo.notebook).read_text(), f"{site_url}public"))
    print(f"{name}: exporting the Studio view {demo.studio_view!r} to WebAssembly ...", flush=True)
    site.parent.mkdir(parents=True, exist_ok=True)
    studio = Path(sys.executable).parent / "marimo-studio"
    subprocess.run([str(studio), "view", "export", demo.studio_view, "--target", str(notebook),
                    "--runtime", "wasm", "-o", str(site), "--force"], check=True,
                   stdout=subprocess.DEVNULL)
    return site


def export_demos(html_out: Path, studio_out: Path | None = None, studio_url: str | None = None,
                 names: list[str] | None = None, work: Path | None = None) -> None:
    """Export demos (default: all): each notebook into `html_out/{name}/` and, when
    `studio_out` is given, its Studio view into `studio_out/{name}/`, which is served at
    `studio_url` + `{name}/`. The wheel is built once, each demo's tile sets once."""
    if studio_out is not None and not (studio_url or "").endswith("/"):
        raise ValueError(f"studio_url must be an absolute URL ending in '/', not {studio_url!r}")
    work = work or OUT / "stage"
    shutil.rmtree(work, ignore_errors=True)
    print("building the mapso wheel ...", flush=True)
    wheel = build_wheel(work / "wheel")
    for name in names or list(DEMOS):
        stage = stage_demo(name, work, wheel)
        export_html_wasm(name, stage, html_out / name)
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
                 [args.demo], work=args.out / "stage")
    print(f"exported {site}/demos/{args.demo}/ and {site}/studio/{args.demo}/")
    if not args.no_serve:
        serve_forever(site, port, f"demos/{args.demo}/")
    return 0


if __name__ == "__main__":
    sys.exit(main())
