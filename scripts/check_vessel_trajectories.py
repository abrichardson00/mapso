"""
Browser check for the WebAssembly export of examples/17_vessel_trajectories.py: open the
exported notebook in headless Chromium, wait for the map, and assert that

- no cell fails, and the vessels tile set renders;
- the map offers no polygon draw tool (vessels are picked by clicking);
- a click on a busy port selects the one trajectory nearest it (its vessel's card appears),
  and the time histogram switches to its km sailed per hour;
- with only tankers kept in the vessel type filter, a click picks a tanker;
- brushing the histogram re-draws the trajectory for the new window;
- the layer control picks one of the map's four layers at a time;
- the data came by range requests (no file was downloaded whole).

Screenshots of each step go to --shots. With --view the same steps drive the marimo-studio
dashboard of the notebook (examples/studio/17_vessel_trajectories/dashboard), whose
clicked vessel is in the header's tiles rather than the notebook's card.

The data is served from the data repository's checkout next to this one
(../mapso-example-data/ais, built by its ais/build.py) unless --remote is given: the
exported page's data URL is rewritten to point at it, so a build is checked before it is
pushed.

    uv run python scripts/export_wasm_demo.py 17_vessel_trajectories --no-serve
    uv run --with playwright python scripts/check_vessel_trajectories.py [--shots DIR] [--remote] [--view]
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
EXPORT = ROOT / "temp" / "wasm_demo" / "site"
SITE = EXPORT / "demos" / "17_vessel_trajectories"
VIEW = EXPORT / "studio" / "17_vessel_trajectories"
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
    parser.add_argument("--site", type=Path, help=f"default {SITE}, or {VIEW} with --view")
    parser.add_argument("--view", action="store_true", help="check the Studio dashboard")
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--remote", action="store_true", help="read the public repository")
    parser.add_argument("--shots", type=Path)
    args = parser.parse_args()
    args.site = args.site or (VIEW if args.view else SITE)
    # what tells the clicked vessel apart: the notebook's card (a heading, a "{type} · MMSI"
    # line, "Trajectory from ... UTC") or the dashboard's tiles
    if args.view:
        ready_text = "Click a trajectory"
        name_sel, kind_sel = ".kpi strong.name", ".kpi.lead .kpi-label"
        window_text = re.compile(r"(shown: )?\w{3} \d\d \w{3}, \d\d:\d\d – .* UTC")
    else:
        ready_text = "Click a vessel."
        name_sel, kind_sel = "h3", None
        window_text = re.compile(r"Trajectory from .* UTC")
    from playwright.sync_api import sync_playwright

    # one server for the page and (unless --remote) the data, at /ais-data/
    root = ROOT / "temp" / "check_vessel_trajectories"
    shutil.rmtree(root, ignore_errors=True)
    shutil.copytree(args.site, root / "page")
    port = free_port(8093)
    if args.view:
        # the export wrote the URL it would be served at (for mapso's wheel): this server's
        config = root / "page" / "_marimo-studio" / "views" / "dashboard" / "config"
        text, n = re.subn(r"PUBLIC_URL = '[^']*'", f"PUBLIC_URL = 'http://127.0.0.1:{port}/page/public'",
                          config.read_text())
        if not n:
            raise SystemExit("the view has no PUBLIC_URL to point at this server")
        config.write_text(text)
    if not args.remote:
        (root / "ais-data").symlink_to(args.data.resolve())
        local = f"http://127.0.0.1:{port}/ais-data"
        if args.view:
            # Studio keeps the notebook's source (twice) in the view's JSON config
            config = root / "page" / "_marimo-studio" / "views" / "dashboard" / "config"
            text, n = DATA_URL.subn(local, config.read_text())
            if not n:
                raise SystemExit("the view has no raw.githubusercontent.com data URL to rewrite")
            config.write_text(text)
        else:
            index = root / "page" / "index.html"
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
            page.get_by_text(ready_text, exact=True).wait_for(timeout=300_000)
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

        assert page.locator(".mapbox-gl-draw_polygon").count() == 0, "a draw tool is shown"
        heading = page.locator(name_sel)
        if kind_sel:
            kind_of = lambda: page.locator(kind_sel).first.inner_text()  # noqa: E731
        else:
            card = page.get_by_text(re.compile(r" · MMSI \d+")).last  # "{type} · MMSI ..."
            kind_of = lambda: card.inner_text().split(" · ")[0]  # noqa: E731

        def click_a_vessel(previous: str | None = None):
            """Click the busy spots in turn until a (different) vessel's card appears."""
            for fx, fy in BUSY_SPOTS:
                spot = (box["x"] + fx * box["width"], box["y"] + fy * box["height"])
                page.mouse.click(*spot)
                for _ in range(10):
                    page.wait_for_timeout(1000)
                    if heading.count() and heading.first.inner_text() != previous:
                        page.wait_for_timeout(2500)
                        return spot, heading.first.inner_text()
            shot(page, args, "no_hit", full_page=True)
            print("\n".join(console[-30:]))
            raise SystemExit("no click found a vessel")

        # 1. a click: the one vessel nearest it, and its km sailed per hour
        spot, clicked = click_a_vessel()
        print(f"click selected: {clicked} ({kind_of()})")
        label = page.locator(".mapso-range .mapso-control-label").first
        print(f"histogram: {label.inner_text()}")
        assert "km sailed" in label.inner_text(), "the histogram did not follow the click"
        page.mouse.move(*corner)
        shot(page, args, "clicked")
        report_bytes("click")

        # 2. the vessel type filter: keep only tankers (alt-click keeps one value), then a
        # click picks the tanker nearest it
        types = page.locator(".mapso-category").first
        types.scroll_into_view_if_needed()
        types.locator(".mapso-category-row", has_text="tanker").click(modifiers=["Alt"])
        page.wait_for_timeout(3000)
        canvas.scroll_into_view_if_needed()
        box = canvas.bounding_box()
        spot, tanker = click_a_vessel(clicked)
        print(f"tankers only: {tanker} ({kind_of()})")
        assert kind_of().startswith("tanker"), kind_of()
        page.mouse.move(*corner)
        shot(page, args, "tanker")
        types.locator(".mapso-control-btn", has_text="all").click()
        page.wait_for_timeout(2000)
        report_bytes("type filter")

        # 3. the time window: brush the middle of the histogram
        when = page.get_by_text(window_text).last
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
        assert options == ["last 2 hours", "trajectory", "latest position", "label"], options
        visible = page.locator(".mapso-layer:not([hidden]) .mapso-layer-name")
        assert visible.all_inner_texts() == ["last 2 hours"], visible.all_inner_texts()
        picker.select_option(label="trajectory")
        assert visible.all_inner_texts() == ["trajectory"], visible.all_inner_texts()
        print("layer control: picker", options)

        # 5. zoomed in on the tanker that was clicked
        if args.shots:
            canvas.scroll_into_view_if_needed()
            page.wait_for_timeout(500)
            box = canvas.bounding_box()
            cx, cy = spot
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
