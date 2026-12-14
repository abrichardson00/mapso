"""
Browser check for the WebAssembly export of examples/17_vessel_trajectories.py: open the
exported notebook in headless Chromium, wait for the map, and assert that

- no cell fails, and the vessels tile set renders;
- a click on a busy port selects the one trajectory nearest it (its vessel's card appears);
- a polygon drawn with the draw tool selects up to 15 (a table; the latest selection
  wins), and the time histogram switches to their km sailed per hour;
- brushing the histogram re-draws the trajectories for the new window;
- the layer control picks one of the map's four layers at a time;
- the data came by range requests (no file was downloaded whole).

Screenshots of each step go to --shots.

The data is served from the data repository's checkout next to this one
(../mapso-example-data/ais, built by its ais/build.py) unless --remote is given: the
exported page's data URL is rewritten to point at it, so a build is checked before it is
pushed.

    uv run python scripts/export_wasm_demo.py 17_vessel_trajectories --no-serve
    uv run --with playwright python scripts/check_vessel_trajectories.py [--shots DIR] [--remote]
"""

from __future__ import annotations

import argparse
import functools
import http.server
import re
import shutil
import sys
import threading
import time
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parent))
from serve_site import PagesLikeHandler, free_port  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "temp" / "wasm_demo" / "site" / "demos" / "17_vessel_trajectories"
DATA = ROOT.parent / "mapso-example-data" / "ais"
DATA_URL = re.compile(r"https://raw\.githubusercontent\.com/[^\"'\\]+/ais")
DATA_URL_QUOTED = re.compile(r"https%3A%2F%2Fraw\.githubusercontent\.com%2F[\w.%-]+?%2Fais(?=%22)")
# spots on the initial view (fractions of the canvas: the map opens as a globe fitted to
# US waters) that are dense with vessels - the Gulf coast off Houston, New Orleans, the
# Florida straits, New York: the check clicks them in turn until one finds a vessel
BUSY_SPOTS = [(0.55, 0.68), (0.57, 0.66), (0.60, 0.65), (0.53, 0.70), (0.50, 0.70), (0.62, 0.64),
              (0.66, 0.62), (0.70, 0.75), (0.80, 0.33), (0.83, 0.36), (0.21, 0.52), (0.23, 0.55)]


def shot(page, args, name: str, full_page: bool = False) -> None:
    if args.shots:
        args.shots.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=args.shots / f"{name}.png", full_page=full_page)


_reported = {"bytes": 0}


def report_bytes(step: str) -> None:
    """The range-read bytes the step cost (what the server sent since the last step)."""
    sent = PagesLikeHandler.served["bytes"]
    print(f"  {step}: {(sent - _reported['bytes']) / 1e6:.1f} MB by range requests")
    _reported["bytes"] = sent


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("--site", type=Path, default=SITE)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--remote", action="store_true", help="read the public repository")
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    from playwright.sync_api import sync_playwright

    # one server for the page and (unless --remote) the data, at /ais-data/
    root = ROOT / "temp" / "check_vessel_trajectories"
    shutil.rmtree(root, ignore_errors=True)
    shutil.copytree(args.site, root / "page")
    port = free_port(8093)
    if not args.remote:
        (root / "ais-data").symlink_to(args.data.resolve())
        index = root / "page" / "index.html"
        local = f"http://127.0.0.1:{port}/ais-data"
        html, n = DATA_URL.subn(local, index.read_text())
        # the page carries the notebook twice: as text and URL-encoded
        html, n_quoted = DATA_URL_QUOTED.subn(quote(local, safe=""), html)
        if not (n and n_quoted):
            raise SystemExit("the page has no raw.githubusercontent.com data URL to rewrite")
        index.write_text(html)
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", port), functools.partial(PagesLikeHandler, directory=str(root)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 1100})
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        console: list[str] = []
        page.on("console", lambda m: console.append(f"{m.type}: {m.text}"))
        t0 = time.time()
        page.goto(f"http://127.0.0.1:{port}/page/")
        canvas = page.locator(".maplibregl-canvas").first
        try:
            canvas.wait_for(timeout=300_000)
            page.get_by_text("Click a vessel, or draw a polygon around some.", exact=True) \
                .wait_for(timeout=300_000)
        except Exception:
            shot(page, args, "failed", full_page=True)
            print("\n".join(console[-40:]))
            print(page.inner_text("body")[-3000:])
            raise
        page.wait_for_timeout(4000)  # the tiles' first render
        print(f"notebook ran in {time.time() - t0:.0f}s")
        page.locator(".mapso-range-plot").first.scroll_into_view_if_needed()
        shot(page, args, "histogram")  # all vessels, no brush yet: the hint in the axis
        canvas.scroll_into_view_if_needed()
        shot(page, args, "vessels")
        report_bytes("page + map loaded")
        box = canvas.bounding_box()
        corner = (box["x"] + 5, box["y"] + box["height"] - 5)  # off the data: no tooltip

        # 1. a click: the one vessel nearest it
        heading = page.locator("h3")
        spot = None
        for fx, fy in BUSY_SPOTS:
            spot = (box["x"] + fx * box["width"], box["y"] + fy * box["height"])
            page.mouse.click(*spot)
            try:
                heading.first.wait_for(timeout=10_000)
                break
            except Exception:  # noqa: BLE001 - open water there: try the next spot
                spot = None
        if spot is None:
            shot(page, args, "no_hit", full_page=True)
            print("\n".join(console[-30:]))
            raise SystemExit("no click found a vessel")
        page.wait_for_timeout(2500)
        clicked = heading.first.inner_text()
        print(f"click selected: {clicked}")
        assert "vessels" not in clicked, "a click should select one vessel"
        page.mouse.move(*corner)
        shot(page, args, "clicked")
        report_bytes("click")

        # 2. a polygon around another busy stretch, with the draw tool
        page.locator(".mapbox-gl-draw_polygon").click()
        cx, cy = box["x"] + 0.80 * box["width"], box["y"] + 0.33 * box["height"]
        r = 40
        corners = [(cx - r, cy - r), (cx + r, cy - r), (cx + r, cy + r), (cx - r, cy + r)]
        for x, y in corners:
            page.mouse.click(x, y)
            page.wait_for_timeout(300)
        page.mouse.click(*corners[0])  # back on the first vertex: finished
        for _ in range(30):
            page.wait_for_timeout(1000)
            if heading.count() and heading.first.inner_text() != clicked:
                break
        polygon = heading.first.inner_text() if heading.count() else ""
        print(f"polygon selected: {polygon}")
        assert polygon and polygon != clicked, "the polygon did not replace the click selection"
        n = int(re.match(r"(\d+) vessels", polygon).group(1)) if "vessels" in polygon else 1
        assert n <= 15, f"a polygon draws at most 15 trajectories, not {n}"
        label = page.locator(".mapso-range .mapso-control-label").first
        page.wait_for_timeout(1500)
        print(f"histogram: {label.inner_text()}")
        assert "km sailed" in label.inner_text(), "the histogram did not follow the selection"
        page.mouse.move(*corner)
        shot(page, args, "polygon")
        report_bytes("polygon")

        # 3. the time window: brush the middle of the histogram
        when = page.get_by_text(re.compile(r"Trajectories from .* UTC")).last
        before = when.inner_text()
        overlay = page.locator(".mapso-range-plot .overlay").first
        overlay.scroll_into_view_if_needed()
        page.wait_for_timeout(500)
        plot = overlay.bounding_box()
        y = plot["y"] + plot["height"] / 2
        page.mouse.move(plot["x"] + 0.25 * plot["width"], y)
        page.mouse.down()
        page.mouse.move(plot["x"] + 0.6 * plot["width"], y, steps=8)
        page.mouse.up()
        for _ in range(20):
            page.wait_for_timeout(1000)
            if when.inner_text() != before:
                break
        after = when.inner_text()
        print(f"time window: {after}")
        page.wait_for_timeout(2000)
        shot(page, args, "window")
        if after == before:
            print(page.inner_text("body")[-1500:])
        assert after != before, "the time window did not change"
        report_bytes("time window")

        # 4. the layer control: a picker of the four layers over one layer's controls
        picker = page.locator(".mapso-layer-picker").first
        options = picker.locator("option").all_inner_texts()
        assert options == ["last 2 hours", "trajectories", "latest positions", "labels"], options
        visible = page.locator(".mapso-layer:not([hidden]) .mapso-layer-name")
        assert visible.all_inner_texts() == ["last 2 hours"], visible.all_inner_texts()
        picker.select_option(label="trajectories")
        assert visible.all_inner_texts() == ["trajectories"], visible.all_inner_texts()
        print("layer control: picker", options)

        # 5. zoomed in on the polygon's trajectories
        if args.shots:
            canvas.scroll_into_view_if_needed()
            page.wait_for_timeout(500)
            box = canvas.bounding_box()
            cx, cy = box["x"] + 0.80 * box["width"], box["y"] + 0.33 * box["height"]
            corner = (box["x"] + 5, box["y"] + box["height"] - 5)
            page.mouse.move(cx, cy)
            for _ in range(6):
                page.mouse.wheel(0, -400)
                page.wait_for_timeout(500)
            page.mouse.move(*corner)
            page.wait_for_timeout(3000)
            shot(page, args, "zoomed")
        failed = [t for t in page.locator(".marimo-error, [data-testid='marimo-error']").all_inner_texts() if t]
        if failed:
            raise SystemExit(f"a cell failed: {failed[0][-2000:]}")
        browser.close()

    problems = [c for c in console if c.startswith(("error", "warning")) and "WebGL" not in c]
    if problems:
        print("console warnings/errors:\n  " + "\n  ".join(dict.fromkeys(problems)))
    print(f"served: {PagesLikeHandler.served}")
    if not args.remote:
        assert PagesLikeHandler.served["requests"] > 0, "no range requests: files went whole"
    if errors:
        raise SystemExit(f"errors: {errors}")
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
