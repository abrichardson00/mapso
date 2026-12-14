"""
The gallery on the docs' landing page: its pictures and its index.

    uv run --with playwright python scripts/gallery.py            # take missing pictures
    uv run --with playwright python scripts/gallery.py --only vessels --view
    uv run python scripts/gallery.py --index-only                 # rewrite gallery.json only

docs/gallery.toml lists the examples (see its header). For each, two pictures of its
notebook's map framed on `bounds`, one with the light basemap and one with the dark, are
written to docs/assets/gallery/{id}-light.jpg and {id}-dark.jpg - only when they are
missing, so delete them to take them again. docs/assets/gallery/gallery.json is the
index the page reads (docs/javascripts/gallery.js): the examples that have both pictures,
with their text and resolved links. scripts/build_docs.py runs all of this.

A picture is taken from the notebook itself, run natively with `marimo run` and driven in
headless Chromium: the map is pinned to fill the window, its controls hidden, framed on the bounds with MapLibre's fitBounds (the widget leaves its map on the
element as `mapsoMap`, js/src/index.js), and shot once every tile has loaded, less CROP of each side (PICTURE_SIZE is what is
left). The page's
scheme is switched by its `dark`/`light` class, which the map follows (theme="auto").
A notebook with a marimo-studio view is served AS that view by `marimo run`; its map is
found in the view's frame all the same.
The examples build their data on first use (examples/example_data.py), so a first
picture of a big one can take minutes.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import tomllib
import urllib.request
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from serve_site import free_port  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
CONFIG = DOCS / "gallery.toml"
OUT = DOCS / "assets" / "gallery"
INDEX = OUT / "gallery.json"
SCHEMES = ("light", "dark")
PICTURE_SIZE = (1200, 800)  # px, after the crop; the gallery shows this aspect (extra.css)
# the fraction cut off each side of the map: the map is drawn larger by that much, framed
# on the bounds, and shot without its edges (the controls' corners, the attribution)
CROP = 0.1
JPEG_QUALITY = 82


@dataclass(frozen=True)
class Example:
    id: str
    notebook: str
    title: str
    blurb: str
    bounds: tuple[float, float, float, float] | None = None
    link: str | None = None
    link_text: str | None = None
    map: int = 0
    pixel_ratio: float = 1.5

    def picture(self, scheme: str) -> Path:
        return OUT / f"{self.id}-{scheme}.jpg"

    def has_pictures(self) -> bool:
        return all(self.picture(s).is_file() for s in SCHEMES)


def repo_url() -> str:
    return tomllib.loads((ROOT / "zensical.toml").read_text())["project"]["repo_url"].rstrip("/")


def load_examples(config: Path = CONFIG) -> list[Example]:
    """docs/gallery.toml's examples, checked."""
    examples = []
    for entry in tomllib.loads(config.read_text()).get("example", []):
        example = Example(**{**entry, "bounds": tuple(entry["bounds"]) if "bounds" in entry else None})
        if not (ROOT / "examples" / example.notebook).is_file():
            raise SystemExit(f"{config.name}: {example.id}: no examples/{example.notebook}")
        if example.bounds is not None:
            west, south, east, north = example.bounds
            if not (west < east and south < north):
                raise SystemExit(f"{config.name}: {example.id}: bounds must be (west, south, east, north)")
        examples.append(example)
    ids = [e.id for e in examples]
    if len(set(ids)) != len(ids):
        raise SystemExit(f"{config.name}: duplicate ids in {ids}")
    return examples


def resolve_link(example: Example) -> tuple[str, str]:
    """The (href, label) of an example's link, relative to the site root (where the
    landing page is): a docs page `a/b.md` is served at `a/b/`."""
    link = example.link
    if link is None:
        return f"{repo_url()}/blob/main/examples/{example.notebook}", example.link_text or "View the notebook"
    if "://" not in link and link.endswith(".md"):
        page = link.removesuffix(".md")
        link = page.removesuffix("index") if page.endswith("index") else page + "/"
    return link, example.link_text or "Open the example"


def index_json(examples: list[Example]) -> tuple[str, list[str]]:
    """gallery.json's text, for the examples that have both pictures, and the ids of the
    ones left out."""
    entries, skipped = [], []
    for example in examples:
        if not example.has_pictures():
            skipped.append(example.id)
            continue
        href, label = resolve_link(example)
        entries.append({
            "id": example.id,
            "title": example.title,
            "blurb": " ".join(example.blurb.split()),
            "href": href,
            "link_text": label,
            "external": "://" in href,
            "images": {s: f"assets/gallery/{example.picture(s).name}" for s in SCHEMES},
        })
    return json.dumps({"examples": entries}, indent=2) + "\n", skipped


def write_index(examples: list[Example]) -> list[str]:
    """Write gallery.json (when it changed); returns the ids of the examples left out."""
    text, skipped = index_json(examples)
    OUT.mkdir(parents=True, exist_ok=True)
    if not INDEX.is_file() or INDEX.read_text() != text:
        INDEX.write_text(text)
    return skipped


def missing(examples: list[Example]) -> list[Example]:
    """Examples with bounds but without both pictures."""
    return [e for e in examples if e.bounds is not None and not e.has_pictures()]


# ---- taking the pictures ------------------------------------------------------------------

# pin the map over the whole window and hide what isn't the map. The style goes in the
# map's own root (marimo renders widgets in a shadow root, which page CSS doesn't reach).
_PIN = """(el, [w, h]) => {
  const root = el.getRootNode();
  const style = document.createElement("style");
  style.textContent = `
    .maplibregl-ctrl-top-left, .maplibregl-ctrl-top-right,
    .maplibregl-ctrl-bottom-left, .mapso-tooltip { display: none !important; }`;
  (root.head ?? root).appendChild(style);
  for (const node of [el.ownerDocument.documentElement, el.ownerDocument.body]) {
    node.style.overflow = "hidden";  // no scrollbar (or its gutter) over the picture
    node.style.scrollbarGutter = "auto";
  }
  Object.assign(el.style, {position: "fixed", left: "0", top: "0", width: w + "px",
                           height: h + "px", zIndex: "2147483647", margin: "0"});
  el.mapsoMap.resize();
}"""

# the page's colour scheme: the map's basemap follows its class (js/src/index.js pageScheme)
_SCHEME = """(scheme) => {
  for (const node of [document.documentElement, document.body]) {
    node.classList.remove("light", "dark");
    node.classList.add(scheme);
  }
  document.documentElement.style.colorScheme = scheme;
}"""

_FIT = """(el, b) => el.mapsoMap.fitBounds([[b[0], b[1]], [b[2], b[3]]],
                                         {padding: 0, animate: false})"""

_SETTLED = """(el) => { const m = el.mapsoMap;
  return m.isStyleLoaded() && m.loaded() && m.areTilesLoaded() && !m.isMoving(); }"""


def _wait_for_server(url: str, server: subprocess.Popen, timeout: float) -> None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if server.poll() is not None:
            raise SystemExit(f"marimo exited ({server.returncode}) before serving {url}")
        try:
            urllib.request.urlopen(url, timeout=2).read()
            return
        except Exception:
            time.sleep(0.5)
    raise SystemExit(f"marimo did not come up at {url}")


def _find_map(page, index: int):
    """(frame, locator) of the page's `index`-th map once its style has loaded, or None.
    `marimo run` of a notebook with a marimo-studio view serves the view, whose cells
    are in an iframe, so every frame is searched."""
    for frame in page.frames:
        try:
            maps = frame.locator(".mapso-map")
            if maps.count() > index and maps.nth(index).evaluate(
                    "el => !!el.mapsoMap && el.mapsoMap.isStyleLoaded()"):
                return frame, maps.nth(index)
        except Exception:  # a frame navigating or detached
            continue
    return None


def _wait_settled(page, el, timeout: float, quiet: float = 1.5) -> None:
    """Until the map has drawn every tile and stayed so for `quiet` seconds (a tile
    arriving can trigger another: a fit, a style swap, a dynamic layer filling)."""
    t0, since = time.time(), None
    while time.time() - t0 < timeout:
        if el.evaluate(_SETTLED):
            since = since or time.time()
            if time.time() - since >= quiet:
                return
        else:
            since = None
        page.wait_for_timeout(250)
    print(f"  warning: the map was still loading after {timeout:.0f}s; taking it anyway", flush=True)


def take_pictures(examples: list[Example], timeout: float = 900, view: bool = False) -> None:
    """Run each example's notebook and take its pictures (all schemes, overwriting)."""
    from playwright.sync_api import sync_playwright

    OUT.mkdir(parents=True, exist_ok=True)
    full = [side / (1 - 2 * CROP) for side in PICTURE_SIZE]  # in picture pixels, before the crop
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=not view,
                                     executable_path=os.environ.get("MAPSO_CHROME") or None)
        for example in examples:
            port = free_port(2780)
            url = f"http://127.0.0.1:{port}/"
            print(f"{example.id}: running examples/{example.notebook} ...", flush=True)
            server = subprocess.Popen(
                [sys.executable, "-m", "marimo", "run", str(ROOT / "examples" / example.notebook),
                 "--headless", "--no-token", "--no-sandbox", "-p", str(port)],
                cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                _wait_for_server(url, server, 120)
                # pixel_ratio N: a map N times smaller in CSS pixels, drawn at N times the
                # density - the same picture, with every circle and line N times bigger
                # against the map
                width, height = (round(side / example.pixel_ratio) for side in full)
                page = browser.new_page(viewport={"width": width, "height": height},
                                        device_scale_factor=example.pixel_ratio)
                page.goto(url)
                t0 = time.time()
                while (found := _find_map(page, example.map)) is None:
                    if time.time() - t0 > timeout:
                        raise SystemExit(f"{example.id}: map {example.map} did not appear in "
                                         f"{timeout:.0f}s (is `map` right in {CONFIG.name}?)")
                    page.wait_for_timeout(1000)
                frame, el = found
                print(f"  map up after {time.time() - t0:.0f}s", flush=True)
                el.evaluate(_PIN, [width, height])
                for scheme in SCHEMES:
                    frame.evaluate(_SCHEME, scheme)
                    page.wait_for_timeout(500)  # the basemap swap starts on a MutationObserver
                    el.evaluate(_FIT, list(example.bounds))
                    _wait_settled(page, el, timeout=180)
                    box = el.bounding_box()  # in the page, whichever frame holds the map
                    page.screenshot(path=str(example.picture(scheme)), type="jpeg", quality=JPEG_QUALITY,
                                    clip={"x": box["x"] + box["width"] * CROP,
                                          "y": box["y"] + box["height"] * CROP,
                                          "width": box["width"] * (1 - 2 * CROP),
                                          "height": box["height"] * (1 - 2 * CROP)})
                    print(f"  wrote {example.picture(scheme).relative_to(ROOT)}", flush=True)
                page.close()
            finally:
                server.terminate()
                try:
                    server.wait(10)
                except subprocess.TimeoutExpired:
                    server.kill()
        browser.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1].strip())
    parser.add_argument("--only", action="append", help="only this example id (repeatable)")
    parser.add_argument("--force", action="store_true", help="retake pictures that exist")
    parser.add_argument("--index-only", action="store_true", help="only rewrite gallery.json")
    parser.add_argument("--view", action="store_true", help="show the browser while taking them")
    parser.add_argument("--timeout", type=float, default=900,
                        help="seconds to wait for a notebook's map (default 900: a first run "
                             "may build the example's data)")
    args = parser.parse_args()
    examples = load_examples()
    if args.only:
        unknown = set(args.only) - {e.id for e in examples}
        if unknown:
            raise SystemExit(f"not in {CONFIG.name}: {sorted(unknown)}")
    if not args.index_only:
        chosen = [e for e in examples if not args.only or e.id in args.only]
        todo = [e for e in chosen if e.bounds is not None] if args.force else missing(chosen)
        if todo:
            take_pictures(todo, timeout=args.timeout, view=args.view)
        else:
            print("gallery: every picture exists (delete one, or pass --force, to retake it)")
    skipped = write_index(examples)
    if skipped:
        print(f"gallery: left out (no pictures yet): {skipped}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
