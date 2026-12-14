"""
Build the docs site (Zensical) with the WASM demos: notebooks embedded in pages, and
marimo-studio views as pages of their own.

    uv run python scripts/build_docs.py              # build site/ for site_url (GitHub Pages)
    uv run python scripts/build_docs.py --serve      # build for localhost and serve it
    uv run python scripts/build_docs.py --no-demos   # pages only (keeps exported demos)
    uv run zensical serve                            # edit pages with live reload

What goes where (scripts/export_wasm_demo.py: DEMOS):

- each notebook, `marimo export html-wasm`ed into docs/demos/{name}/, shown full screen
  by examples/earthquakes/marimo.md and linked from its Studio view ("notebook");
- each Studio view, `marimo-studio view export --runtime wasm`ed into docs/studio/{name}/,
  shown full screen by examples/earthquakes/dashboard.md;
- the Shiny example (examples/shiny/app.py), `shinylive export`ed into docs/shinylive/
  (scripts/export_shinylive.py), shown full screen by examples/earthquakes/shiny.md;
- the Jupyter example (examples/jupyter/earthquakes.ipynb), `jupyter lite build` into
  docs/jupyterlite/ (scripts/export_jupyterlite.py), shown full screen by
  examples/earthquakes/jupyter.md;
- the landing page's gallery (docs/gallery.toml): pictures of the examples it lists, taken
  by scripts/gallery.py into docs/assets/gallery/ only when missing (they are committed),
  and the gallery.json the page reads.

All are gitignored and copied through by Zensical as plain static files, so the site is
self-contained: a reader's browser runs Python (Pyodide), DuckDB and mapso itself.

A Studio view has the absolute URL of its public/ folder baked in (see
export_wasm_demo.py), so the build must know where the site is served: --base-url, by
default zensical.toml's site_url; --serve builds for http://127.0.0.1:{port}/ instead.
That is also why the site is served by scripts/serve_site.py, not `zensical serve`: a
Studio view needs CORS headers (as GitHub Pages sends), and range reads need Range.

The brand tokens (docs/stylesheets/tokens.css) are copied into every Studio view as
src/tokens.css before exporting, so the docs and the views share one theme.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from export_jupyterlite import export_jupyterlite  # noqa: E402
from export_shinylive import NAME as SHINY_APP  # noqa: E402
from export_shinylive import export_shinylive  # noqa: E402
from export_wasm_demo import DEMOS, EXAMPLES, ROOT, export_demos  # noqa: E402
from gallery import load_examples, missing, write_index  # noqa: E402
from serve_site import free_port, serve_forever  # noqa: E402

DOCS = ROOT / "docs"
SITE = ROOT / "site"
DEMOS_DIR = DOCS / "demos"
STUDIO_DIR = DOCS / "studio"
SHINYLIVE_DIR = DOCS / "shinylive"
JUPYTERLITE_DIR = DOCS / "jupyterlite"
TOKENS = DOCS / "stylesheets" / "tokens.css"


def site_url() -> str:
    return tomllib.loads((ROOT / "zensical.toml").read_text())["project"]["site_url"]


def view_token_copies() -> list[Path]:
    """Every Studio view's copy of the brand tokens (src/tokens.css)."""
    return sorted((EXAMPLES / "studio").glob("*/*/src/tokens.css"))


def sync_tokens() -> None:
    """Refresh each Studio view's copy of docs/stylesheets/tokens.css."""
    tokens = TOKENS.read_bytes()
    for copy in view_token_copies():
        if copy.read_bytes() != tokens:
            shutil.copyfile(TOKENS, copy)
            print(f"updated {copy.relative_to(ROOT)} from {TOKENS.relative_to(ROOT)}", flush=True)


def gallery() -> None:
    """Take the gallery's missing pictures (scripts/gallery.py, with Playwright) and
    rewrite its gallery.json. A failure leaves the example out of the gallery, not the
    build broken."""
    examples = load_examples()
    if todo := missing(examples):
        print(f"gallery: taking pictures of {[e.id for e in todo]} ...", flush=True)
        took = subprocess.run(["uv", "run", "--with", "playwright", "python",
                               str(ROOT / "scripts" / "gallery.py")], cwd=ROOT).returncode
        if took:
            print("warning: gallery pictures failed (see above): run scripts/gallery.py", flush=True)
    if skipped := write_index(examples):
        print(f"warning: the gallery leaves out {skipped}: no pictures yet", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("--serve", action="store_true",
                        help="build for localhost, then serve (no live reload: see the docstring)")
    parser.add_argument("--port", type=int, default=8000,
                        help="port for --serve (default 8000, or a free one if that is taken)")
    parser.add_argument("--base-url", default=None,
                        help="the URL the site will be served at (default: zensical.toml's site_url)")
    parser.add_argument("--no-demos", action="store_true", help="skip exporting the WASM demos")
    parser.add_argument("--demo", action="append", choices=sorted(DEMOS),
                        help="export only this marimo demo (repeatable; default: all)")
    parser.add_argument("--no-shinylive", action="store_true",
                        help="skip exporting the Shiny app (shinylive)")
    parser.add_argument("--no-jupyterlite", action="store_true",
                        help="skip exporting the Jupyter notebook (JupyterLite)")
    args = parser.parse_args()

    port = free_port(args.port) if args.serve else None
    if port is not None and port != args.port:
        print(f"port {args.port} is in use: serving on {port}", flush=True)
    base = args.base_url or (f"http://127.0.0.1:{port}/" if args.serve else site_url())
    base = base if base.endswith("/") else base + "/"

    tools = [Path(sys.executable).parent / tool for tool in ("marimo-studio", "shinylive", "zensical")]
    if missing_tools := [tool.name for tool in tools if not tool.exists()]:
        raise SystemExit(f"{', '.join(missing_tools)} not installed: the docs build needs the "
                         "`docs` extra (`uv sync`, whose dev group includes it, or "
                         "`uv sync --extra docs`)")
    sync_tokens()
    gallery()
    if not args.no_demos:
        print(f"exporting the demos for {base}", flush=True)
        export_demos(DEMOS_DIR, STUDIO_DIR, f"{base}studio/", args.demo)
        if not args.no_shinylive:
            export_shinylive(SHINYLIVE_DIR)
        if not args.no_jupyterlite:
            export_jupyterlite(JUPYTERLITE_DIR)
    missing = [name for name in DEMOS if not (DEMOS_DIR / name / "index.html").exists()]
    missing += [f"studio/{name}" for name, demo in DEMOS.items()
                if demo.studio_view and not (STUDIO_DIR / name / "index.html").exists()]
    if not (SHINYLIVE_DIR / SHINY_APP / "index.html").exists():
        missing.append(f"shinylive/{SHINY_APP}")
    if not (JUPYTERLITE_DIR / "notebooks" / "index.html").exists():
        missing.append("jupyterlite")
    if missing:
        print(f"warning: demos not exported yet (their pages will be empty): {missing}", flush=True)

    built = subprocess.run(["zensical", "build"], cwd=ROOT).returncode
    if built or not args.serve:
        return built
    serve_forever(SITE, port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
