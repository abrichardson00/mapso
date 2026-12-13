"""
Browser check for mapso in Shiny (examples/shiny/app.py, through shinywidgets): start the
app, open it in headless Chromium and assert that

- the map widget mounts (a MapLibre canvas) and gets its snapshot;
- vector tiles arrive: the browser's tile requests (custom comm messages) are answered
  with NON-EMPTY binary buffers over shinywidgets' comm - read off the Shiny websocket,
  where shinywidgets carries a buffer as base64 - and none failed;
- the earthquakes are drawn (the map's pixels change when the layer is hidden);
- the table follows the map: zooming in shrinks the viewport selection, brushing the
  magnitude histogram narrows it, and a polygon drawn in "polygons" mode selects inside it.

    uv run --with shiny --with shinywidgets --with playwright python scripts/check_shiny.py [screenshot_dir]

Playwright needs a Chromium (`uv run --with playwright playwright install chromium`), or
set MAPSO_CHROME to an existing binary.
"""

import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "examples" / "shiny" / "app.py"
CHROME = os.environ.get("MAPSO_CHROME")
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else None


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for_server(base: str, proc: subprocess.Popen, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if proc.poll() is not None:
            raise SystemExit(f"shiny exited with {proc.returncode}")
        try:
            urllib.request.urlopen(base + "/", timeout=2).read()
            return
        except Exception:
            time.sleep(0.5)
    raise SystemExit("shiny server did not come up")


def wait_until(fn, timeout=60, label=""):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        last = fn()
        if last:
            return last
        time.sleep(0.25)
    raise AssertionError(f"timed out: {label} (last: {last!r})")


# Records shinywidgets' comm traffic on the Shiny websocket, from inside the page (a
# wrapped WebSocket): the browser's tile requests and Python's tile replies, with the size
# of the binary buffer each reply carried (shinywidgets sends a buffer as base64).
SPY = """
window.__mapsoTiles = {requests: 0, replies: [], errors: []};
const NativeWebSocket = window.WebSocket;
window.WebSocket = function (...args) {
  const ws = new NativeWebSocket(...args);
  const stats = window.__mapsoTiles;
  const send = ws.send.bind(ws);
  ws.send = (data) => {
    if (typeof data === "string" && data.includes("shinywidgets_comm_send")
        && /type\\W+tile\\W/.test(data)) stats.requests++;
    return send(data);
  };
  ws.addEventListener("message", (event) => {
    if (typeof event.data !== "string" || !event.data.includes("shinywidgets_comm_msg")) return;
    try {
      const inner = JSON.parse(JSON.parse(event.data).custom.shinywidgets_comm_msg);
      const content = inner.content?.data?.content;
      if (content?.type !== "tile") return;
      if (content.error) { stats.errors.push(content.error); return; }
      const b64 = inner.buffers?.[0];
      stats.replies.push(b64 ? atob(b64).length : -1);
    } catch (err) { /* not a comm message we know */ }
  });
  return ws;
};
window.WebSocket.prototype = NativeWebSocket.prototype;
Object.assign(window.WebSocket, NativeWebSocket);
"""


class CommSpy:
    """The tile traffic SPY recorded in the page."""

    def __init__(self, page):
        self.page = page
        page.add_init_script(SPY)

    def _stats(self):
        return self.page.evaluate("window.__mapsoTiles")

    @property
    def requests(self) -> int:
        return self._stats()["requests"]

    @property
    def replies(self) -> list[int]:
        return self._stats()["replies"]

    @property
    def errors(self) -> list[str]:
        return self._stats()["errors"]


def summary_count(page) -> int | None:
    txt = page.locator("#summary").inner_text()
    m = re.search(r"([\d,]+) earthquakes selected", txt)
    return int(m.group(1).replace(",", "")) if m else None


def table_rows(page) -> int:
    return page.locator("#quakes tbody tr").count()


def map_pixels(page) -> bytes:
    return page.locator(".mapso-map canvas.maplibregl-canvas").first.screenshot()


def drag(page, box, f0, f1, fy=0.5):
    y = box["y"] + box["height"] * fy
    x0, x1 = box["x"] + box["width"] * f0, box["x"] + box["width"] * f1
    page.mouse.move(x0, y)
    page.mouse.down()
    for i in range(1, 11):
        page.mouse.move(x0 + (x1 - x0) * i / 10, y)
    page.mouse.up()


def main():
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen(
        [sys.executable, "-m", "shiny", "run", "--port", str(port), str(APP)],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        wait_for_server(base, proc)
        run_checks(base)
    finally:
        proc.terminate()
        try:
            out, _ = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, _ = proc.communicate()
        errors = [line for line in out.splitlines() if "Traceback" in line or "ERROR" in line]
        if errors:
            print("server log errors:\n  " + "\n  ".join(errors[:20]))


def run_checks(base: str):
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True)
        page = browser.new_page(viewport={"width": 1400, "height": 1100})
        console_errors = []
        page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
        spy = CommSpy(page)
        page.goto(base + "/")

        # ---- the map mounts and vector tiles come back as binary buffers -----------------
        page.locator(".mapso-map canvas.maplibregl-canvas").first.wait_for(timeout=60_000)
        print("map canvas mounted")
        wait_until(lambda: any(n > 0 for n in spy.replies), label="a non-empty tile reply")
        time.sleep(2)  # let the first screen of tiles finish
        print(f"tiles: {spy.requests} requested, {len(spy.replies)} answered, "
              f"{sum(n > 0 for n in spy.replies)} non-empty, {sum(spy.replies)} bytes, "
              f"errors: {spy.errors[:3]}")
        assert not spy.errors, f"tile errors: {spy.errors[:3]}"

        # 0 until the map's first view_state reaches Python
        n0 = wait_until(lambda: summary_count(page), label="a non-zero viewport selection")
        wait_until(lambda: table_rows(page) > 0, label="table rows")
        print(f"initial viewport selection: {n0:,} quakes, table shows {table_rows(page)} rows")
        if SHOTS:
            SHOTS.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=str(SHOTS / "shiny_initial.png"), full_page=True)

        # ---- the quakes are drawn: hiding the layer changes the map's pixels -------------
        with_data = map_pixels(page)
        layer_toggle = page.locator("#layers input[type=checkbox]").first
        layer_toggle.click()
        time.sleep(1.5)
        without = map_pixels(page)
        layer_toggle.click()
        time.sleep(1.5)
        assert with_data != without, "hiding the layer did not change the map: nothing drawn?"
        print("layer control: hiding the layer changes the map (features are drawn)")

        # ---- pan/zoom: the viewport table follows ------------------------------------------
        canvas = page.locator(".mapso-map canvas.maplibregl-canvas").first
        box = canvas.bounding_box()
        page.mouse.move(box["x"] + box["width"] * 0.5, box["y"] + box["height"] * 0.5)
        for _ in range(6):
            page.mouse.wheel(0, -400)
            time.sleep(0.3)
        n1 = wait_until(lambda: (c := summary_count(page)) is not None and c < n0 and c,
                        label="the count to drop after zooming in")
        print(f"after zooming in: {n1:,} quakes in view (was {n0:,})")

        # ---- brush the magnitude histogram: the filter narrows the selection --------------
        overlay = page.locator("#magnitude .mapso-range .overlay").first
        overlay.scroll_into_view_if_needed()
        drag(page, overlay.bounding_box(), 0.6, 0.95)
        n2 = wait_until(lambda: (c := summary_count(page)) is not None and c < n1 and c,
                        label="the count to drop after brushing magnitude")
        value = page.locator("#magnitude .mapso-control-value").inner_text().strip()
        print(f"after brushing magnitude ({value}): {n2:,} quakes")

        # ---- polygons mode + draw a polygon: the table shows what is inside -----------------
        page.locator("#mode .mapso-select select").select_option(label="Drawn polygons")
        wait_until(lambda: summary_count(page) == 0, label="no polygon drawn yet -> 0")
        print("selection mode -> polygons: 0 selected before drawing")
        page.locator(".mapbox-gl-draw_polygon").first.click()
        canvas.scroll_into_view_if_needed()
        box = canvas.bounding_box()
        pts = [(0.15, 0.15), (0.85, 0.15), (0.85, 0.85), (0.15, 0.85)]
        for fx, fy in pts:
            page.mouse.click(box["x"] + box["width"] * fx, box["y"] + box["height"] * fy)
            time.sleep(0.2)
        page.mouse.click(box["x"] + box["width"] * pts[0][0], box["y"] + box["height"] * pts[0][1])
        n3 = wait_until(lambda: (c := summary_count(page)) and c > 0 and c,
                        label="a polygon selection")
        print(f"drew a polygon: {n3:,} quakes inside (viewport had {n2:,})")
        assert n3 <= n2, "polygon inside the viewport selected more than the viewport"
        if SHOTS:
            page.screenshot(path=str(SHOTS / "shiny_polygon.png"), full_page=True)

        print(f"tiles total: {spy.requests} requested, {len(spy.replies)} answered "
              f"({sum(spy.replies):,} bytes), {len(spy.errors)} errors")
        relevant = [e for e in console_errors if "mapso" in e.lower() or "widget" in e.lower()]
        if relevant:
            print("console errors:", relevant[:5])
        browser.close()
    print("OK")


if __name__ == "__main__":
    main()
