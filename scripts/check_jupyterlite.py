"""
Browser check for the JupyterLite export of examples/jupyter/earthquakes.ipynb (a Jupyter
notebook with a Pyodide kernel, no server): serve the export, open the notebook in
headless Chromium, run every cell and assert that

- no cell fails, and the map renders with its two histograms;
- the on_selection summary reports the whole catalogue in view;
- zooming the map in narrows it (the kernel follows the map);
- the tiles were range-read (the server answered Range requests: mapso's browser-only
  fsspec dependency came along with `piplite.install("mapso")`).

    uv run python scripts/export_jupyterlite.py --no-serve
    uv run --with playwright python scripts/check_jupyterlite.py [site_dir] [--shots DIR] [--proxy]

`--proxy`: as in scripts/check_shinylive.py, for a sandbox where headless Chromium has
no network of its own.
"""

from __future__ import annotations

import argparse
import functools
import http.server
import os
import re
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from serve_site import PagesLikeHandler, free_port  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "temp" / "jupyterlite" / "site"
PAGE = "notebooks/index.html?path=earthquakes.ipynb"
SUMMARY = re.compile(r"([\d,]+) quakes in view, mean magnitude")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("site", nargs="?", type=Path, default=SITE)
    parser.add_argument("--shots", type=Path)
    parser.add_argument("--proxy", action="store_true")
    args = parser.parse_args()
    # so the service worker's requests are routed too (--proxy)
    os.environ["PW_EXPERIMENTAL_SERVICE_WORKER_NETWORK_EVENTS"] = "1"
    from playwright.sync_api import sync_playwright  # after the env var is set

    port = free_port(8092)
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", port), functools.partial(PagesLikeHandler, directory=str(args.site)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(viewport={"width": 1400, "height": 1000})
        if args.proxy:
            def proxy(route):
                for _ in range(3):
                    try:
                        return route.fulfill(response=route.fetch(timeout=60_000))
                    except Exception as e:  # noqa: BLE001 - retried, then reported
                        error = e
                errors.append(f"proxy: {route.request.url}: {error}")
                route.abort()
            context.route(lambda url: not url.startswith(f"http://127.0.0.1:{port}"), proxy)
        page = context.new_page()
        page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        page.goto(f"http://127.0.0.1:{port}/{PAGE}")
        page.wait_for_selector(".jp-Notebook", timeout=120_000)
        # the kernel starts with the page; Run All queues behind it
        page.get_by_text("Python (Pyodide)").first.wait_for(timeout=180_000)
        page.wait_for_timeout(3000)
        page.get_by_role("menuitem", name="Run", exact=True).click()
        page.get_by_text("Run All Cells", exact=True).click()

        def summary() -> int | None:
            match = SUMMARY.search(page.inner_text("body"))
            return int(match[1].replace(",", "")) if match else None

        t0 = time.time()
        while summary() is None:
            failed = page.locator("[data-mime-type='application/vnd.jupyter.error']")
            if failed.count():
                raise SystemExit(f"a cell failed:\n{failed.first.inner_text()[-2000:]}")
            if time.time() - t0 > 300:
                raise SystemExit(f"the notebook never finished; errors: {errors}")
            page.wait_for_timeout(2000)
        initial = summary()
        print(f"notebook ran in {time.time() - t0:.0f}s: {initial:,} quakes in view")

        canvas = page.locator(".maplibregl-canvas").first
        canvas.scroll_into_view_if_needed()
        for marker in ("quakes · DateTime", "quakes · Magnitude"):
            assert page.get_by_text(marker).count(), f"no {marker!r} histogram"
        page.wait_for_timeout(3000)
        if args.shots:
            args.shots.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=args.shots / "jupyterlite_map.png")

        box = canvas.bounding_box()
        page.mouse.move(box["x"] + box["width"] * 0.6, box["y"] + box["height"] * 0.7)
        for _ in range(4):
            page.mouse.wheel(0, -300)
            page.wait_for_timeout(400)
        for _ in range(30):
            page.wait_for_timeout(1000)
            if (summary() or initial) < initial:
                break
        zoomed = summary()
        print(f"after zooming in: {zoomed:,} quakes in view")
        assert zoomed < initial, "the summary did not follow the zoom"
        if args.shots:
            page.screenshot(path=args.shots / "jupyterlite_zoomed.png")
        browser.close()

    ranges = PagesLikeHandler.served["requests"]
    print(f"range requests answered: {ranges}")
    assert ranges > 0, "no range requests: the tile files were downloaded whole"
    bad = [e for e in errors if e.startswith("pageerror")]
    if bad:
        raise SystemExit(f"errors: {bad}")
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
