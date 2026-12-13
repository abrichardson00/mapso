"""
Browser check for the shinylive export of examples/shiny/app.py (Shiny + mapso in
Pyodide, no server): serve the export, open it in headless Chromium and assert that

- the app renders (the summary line appears inside shinylive's app iframe);
- brushing the magnitude histogram narrows the viewport selection;
- zooming the map in narrows it again;
- in "Clicked point" mode a click on a quake selects a handful of rows.

    uv run --extra docs python scripts/export_shinylive.py --no-serve
    uv run --with playwright python scripts/check_shinylive.py [site_dir] [--shots DIR] [--proxy]

The first load downloads packages from PyPI (micropip): if the headless browser can't reach
the network where Python can (a sandbox), `--proxy` fetches every non-local request through
Playwright instead (PW_EXPERIMENTAL_SERVICE_WORKER_NETWORK_EVENTS=1 is set for that, since
shinylive's service worker makes some of them).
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
SITE = ROOT / "temp" / "shinylive" / "site"


def count(text: str) -> int:
    return int(re.match(r"([\d,]+) earthquakes selected", text)[1].replace(",", ""))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("site", nargs="?", type=Path, default=SITE)
    parser.add_argument("--shots", type=Path)
    parser.add_argument("--proxy", action="store_true")
    args = parser.parse_args()
    # so the service worker's requests are routed too (--proxy)
    os.environ["PW_EXPERIMENTAL_SERVICE_WORKER_NETWORK_EVENTS"] = "1"
    from playwright.sync_api import sync_playwright  # after the env var is set

    port = free_port(8090)
    server = http.server.ThreadingHTTPServer(
        ("127.0.0.1", port), functools.partial(PagesLikeHandler, directory=str(args.site)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    errors: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(viewport={"width": 1300, "height": 1000})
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
        page.goto(f"http://127.0.0.1:{port}/earthquakes/")

        # shinylive renders the app into an iframe of its own
        t0 = time.time()
        while True:
            frame = next((f for f in page.frames if f.locator("#summary").count()), None)
            if frame and "selected" in frame.locator("#summary").inner_text():
                break
            if time.time() - t0 > 300:
                raise SystemExit(f"the app never rendered; errors: {errors}")
            page.wait_for_timeout(2000)
        print(f"app rendered in {time.time() - t0:.0f}s")
        summary = lambda: frame.locator("#summary").inner_text()  # noqa: E731

        def settle(previous: str) -> str:
            for _ in range(30):
                page.wait_for_timeout(1000)
                if summary() != previous:
                    page.wait_for_timeout(1000)
                    return summary()
            return summary()

        initial = summary()
        print("initial:", initial)

        box = frame.locator("#magnitude svg").first.bounding_box()
        y = box["y"] + box["height"] * 0.4
        page.mouse.move(box["x"] + box["width"] * 0.3, y)
        page.mouse.down()
        page.mouse.move(box["x"] + box["width"] * 0.98, y, steps=10)
        page.mouse.up()
        brushed = settle(initial)
        print("after brushing magnitude:", brushed)
        assert count(brushed) < count(initial), "the brush did not narrow the selection"

        canvas = frame.locator("#map .maplibregl-canvas").first.bounding_box()
        cx, cy = canvas["x"] + canvas["width"] * 0.62, canvas["y"] + canvas["height"] * 0.75
        page.mouse.move(cx, cy)
        for _ in range(5):
            page.mouse.wheel(0, -300)
            page.wait_for_timeout(300)
        zoomed = settle(brushed)
        print("after zooming in:", zoomed)
        assert count(zoomed) < count(brushed), "zooming in did not narrow the selection"
        if args.shots:
            args.shots.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=args.shots / "shinylive_zoomed.png")

        select = frame.locator(".mapso-select select").first
        select.select_option(label="Clicked point")
        page.wait_for_timeout(2000)
        page.mouse.click(cx, cy)
        clicked = settle(summary())
        print("after a click:", clicked)
        assert "(click)" in clicked and 0 < count(clicked) < count(zoomed), clicked
        if args.shots:
            page.screenshot(path=args.shots / "shinylive_clicked.png")
        browser.close()

    page_errors = [e for e in errors if e.startswith("pageerror")]
    if page_errors:
        raise SystemExit(f"page errors: {page_errors}")
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
