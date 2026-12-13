"""
Load a page written by Map.export_html in headless Chromium and check that it draws.

    uv run --with playwright python scripts/check_static_embed.py site/ [--screenshot out.png]

Serves `site/` with scripts/serve_site.py (which answers the HTTP Range requests the
pmtiles protocol makes), opens index.html, waits for the map to go idle, and asserts:
every layer of the page drew features (``map.queryRenderedFeatures``), the PMTiles files
were read with range requests, hovering a point shows its tooltip, and the console
logged no errors. Zooms in once and checks again, so the deeper tiles are read too.

Browser: Playwright's Chromium (`uv run --with playwright playwright install chromium`),
or MAPSO_CHROME=<path to a chrome binary>.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from serve_site import PagesLikeHandler, start  # noqa: E402

IDLE = """() => new Promise((resolve) => {
    if (window.map && map.loaded() && map.areTilesLoaded()) return resolve(true);
    map.once("idle", () => resolve(true));
})"""

COUNTS = """() => Object.fromEntries(map.getStyle().layers
    .filter((l) => l.source && l.source.endsWith("_pmtiles"))
    .map((l) => [l.id, map.queryRenderedFeatures({ layers: [l.id] }).length]))"""


def _fetch_with_retries(route) -> None:
    """Fetch the page's CDN / basemap requests through Playwright's own HTTP client, with
    retries: headless Chromium's sockets here dropped the odd request
    (ERR_SOCKET_NOT_CONNECTED), which would fail the check for a reason that isn't the
    page's. The local server's requests (the PMTiles range reads) are not routed."""
    error = None
    for _ in range(3):
        try:
            route.fulfill(response=route.fetch())
            return
        except Exception as err:  # noqa: BLE001 - retried, then reported by the abort
            error = err
    print(f"could not fetch {route.request.url}: {error}", file=sys.stderr)
    route.abort()


# the screen position of a rendered feature of a layer that has a tooltip
TOOLTIP_TARGET = """() => {
    const cfg = JSON.parse(document.getElementById("mapso-config").textContent);
    for (const id of Object.keys(cfg.tooltips)) {
        const f = map.queryRenderedFeatures({ layers: [id] })
            .find((f) => f.geometry.type === "Point");
        if (f) { const p = map.project(f.geometry.coordinates); return [p.x, p.y]; }
    }
    return null;
}"""


def _hover_tooltip(page) -> str | None:
    """Hover a point feature of a layer with a tooltip; the tooltip's text, or None when
    the page has no such layer. Raises if the tooltip does not show."""
    target = page.evaluate(TOOLTIP_TARGET)
    if target is None:
        return None
    box = page.locator("#map").bounding_box()
    page.mouse.move(box["x"] + target[0], box["y"] + target[1])
    page.wait_for_selector(".mapso-tooltip", timeout=5_000)
    return page.inner_text(".mapso-tooltip")


def check(directory: Path, screenshot: Path | None = None) -> dict:
    from playwright.sync_api import sync_playwright

    server = start(directory)
    url = f"http://127.0.0.1:{server.server_address[1]}/index.html"
    errors: list[str] = []
    try:
        with sync_playwright() as pw:
            launch = {"executable_path": os.environ["MAPSO_CHROME"]} if os.environ.get("MAPSO_CHROME") else {}
            browser = pw.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader"], **launch)
            page = browser.new_page(viewport={"width": 1100, "height": 750})
            page.on("console", lambda msg: errors.append(msg.text) if msg.type == "error" else None)
            page.on("pageerror", lambda err: errors.append(str(err)))
            page.on("response", lambda r: errors.append(f"HTTP {r.status} {r.url}") if r.status >= 400 else None)
            page.route("https://**/*", _fetch_with_retries)
            page.goto(url)
            page.wait_for_function("() => window.map && map.getStyle() && "
                                   "map.getStyle().layers.some((l) => (l.source || '').endsWith('_pmtiles'))",
                                   timeout=60_000)
            page.evaluate(IDLE)
            counts = page.evaluate(COUNTS)
            tooltip = _hover_tooltip(page)
            if screenshot:
                page.screenshot(path=str(screenshot))
            page.evaluate("() => map.jumpTo({ zoom: map.getZoom() + 3 })")
            page.evaluate(IDLE)
            zoomed = page.evaluate(COUNTS)
            browser.close()
    finally:
        server.shutdown()
    result = {"counts": counts, "tooltip": tooltip, "zoomed_in": zoomed, "range_requests": PagesLikeHandler.served["requests"],
              "errors": errors}
    assert counts and all(n > 0 for n in counts.values()), f"a layer drew nothing: {counts}"
    assert any(n > 0 for n in zoomed.values()), f"nothing drawn zoomed in: {zoomed}"
    assert PagesLikeHandler.served["requests"] > 0, "no range requests: were the PMTiles read?"
    assert not errors, f"console errors: {errors}"
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    parser.add_argument("directory", type=Path, help="a folder written by Map.export_html")
    parser.add_argument("--screenshot", type=Path, help="save a screenshot of the first view here")
    args = parser.parse_args()
    print(check(args.directory, args.screenshot))
    return 0


if __name__ == "__main__":
    sys.exit(main())
