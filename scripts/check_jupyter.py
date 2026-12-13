"""
Browser check for Jupyter: start a real JupyterLab, open examples/jupyter/earthquakes.ipynb
in headless Chromium, run it, and drive the map and its controls - asserting both what
the page shows and what the kernel saw:

- the map renders, with vector tiles (render="mvt") served over the comm
- panning updates the viewport table (JupyterMap.selection_output)
- drawing a polygon fills the polygon table; clicking the map fills the click table
- the DateTime histogram's brush filters the map and the tables
- the layer control switches the layer's type and opacity, and the map redraws
- a render="geojson" map in an added cell renders and follows a pan too

Run (it starts and stops its own server):

    uv run --with jupyterlab --with playwright python scripts/check_jupyter.py [screenshot_dir]

Playwright needs a Chromium: its own download (`uv run --with playwright playwright
install chromium`), or set MAPSO_CHROME to an existing binary. JupyterLab finds the
anywidget / ipywidgets frontend extensions in the PROJECT environment, which `uv run
--with` keeps apart from its own: JUPYTER_PATH is pointed at it here.
"""

import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOK = "examples/jupyter/earthquakes.ipynb"
TOKEN = "mapso-check"
SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else None
CHROME = os.environ.get("MAPSO_CHROME")

# run code in the notebook's kernel, collecting what it prints
KERNEL_EXEC = """async (code) => {
  const kernel = window.jupyterapp.shell.currentWidget.sessionContext.session.kernel;
  const future = kernel.requestExecute({ code, store_history: false });
  let out = "";
  future.onIOPub = (msg) => {
    const c = msg.content;
    if (c.name === "stdout" && c.text) out += c.text;
    if (c.ename) out += `ERROR ${c.ename}: ${c.evalue}\\n`;
  };
  await future.done;
  return out;
}"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def jupyter_path():
    """Every share/jupyter next to a site-packages on sys.path: the project venv's holds
    the anywidget and @jupyter-widgets labextensions."""
    found = []
    for entry in sys.path:
        p = Path(entry)
        if p.name == "site-packages":
            share = p.parents[2] / "share" / "jupyter"
            if (share / "labextensions").is_dir() and str(share) not in found:
                found.append(str(share))
    return os.pathsep.join(found + [os.environ.get("JUPYTER_PATH", "")]).strip(os.pathsep)


def start_server(port):
    env = {**os.environ, "JUPYTER_PATH": jupyter_path()}
    proc = subprocess.Popen(
        [sys.executable, "-m", "jupyterlab", "--no-browser", f"--port={port}",
         f"--ServerApp.token={TOKEN}", "--ServerApp.root_dir=" + str(ROOT),
         "--LabApp.expose_app_in_browser=True"],  # window.jupyterapp, to run cells
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    t0 = time.time()
    while time.time() - t0 < 90:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status?token={TOKEN}", timeout=2)
            return proc
        except Exception:
            time.sleep(0.5)
    proc.kill()
    raise SystemExit("jupyter lab did not come up")


class Lab:
    def __init__(self, page):
        self.page = page

    def py(self, code):
        out = self.page.evaluate(KERNEL_EXEC, code)
        if "ERROR" in out:
            raise AssertionError(f"kernel: {out}")
        return out

    def val(self, expr):
        """A JSON-able Python expression, evaluated in the kernel."""
        return json.loads(self.py(f"import json as _j; print(_j.dumps({expr}, default=str))"))

    def wait(self, expr, pred=bool, timeout=60, label=""):
        t0, last = time.time(), None
        while time.time() - t0 < timeout:
            last = self.val(expr)
            if pred(last):
                return last
            time.sleep(0.5)
        self.shot("fail")
        raise AssertionError(f"{label or expr}: last saw {last!r}")

    def wait_text(self, cell_marker, pred, timeout=60, label=""):
        t0, last = time.time(), None
        while time.time() - t0 < timeout:
            last = self.output_text(cell_marker)
            if pred(last):
                return last
            time.sleep(0.5)
        self.shot("fail")
        raise AssertionError(f"{label}: output was {last!r}")

    def output_text(self, cell_marker):
        """The output of the (first) cell whose source contains cell_marker."""
        return self.page.evaluate("""(marker) => {
          for (const cell of document.querySelectorAll('.jp-CodeCell')) {
            const src = cell.querySelector('.jp-InputArea')?.textContent ?? '';
            if (src.includes(marker)) return cell.querySelector('.jp-OutputArea')?.textContent ?? '';
          }
          return null;
        }""", cell_marker)

    def wait_idle(self, timeout=300):
        self.page.wait_for_function(
            "window.jupyterapp.shell.currentWidget.sessionContext.session.kernel.status === 'idle'",
            timeout=timeout * 1000)

    def map_box(self, index=0):
        canvas = self.page.locator(".mapso-map canvas.maplibregl-canvas").nth(index)
        canvas.scroll_into_view_if_needed()
        time.sleep(0.5)
        return canvas.bounding_box()

    def drag(self, x0, y0, x1, y1, steps=12):
        m = self.page.mouse
        m.move(x0, y0)
        m.down()
        for i in range(1, steps + 1):
            m.move(x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps)
        time.sleep(0.4)  # hold still before releasing: no MapLibre inertia fling
        m.up()

    def map_shot(self, index=0):
        return self.page.locator(".mapso-map").nth(index).screenshot()

    def shot(self, name):
        if SHOTS is not None:
            SHOTS.mkdir(parents=True, exist_ok=True)
            self.page.screenshot(path=str(SHOTS / f"{name}.png"))

    def add_cell(self, source):
        """Append a code cell at the end of the notebook and run it."""
        self.page.evaluate("""(source) => {
          const panel = window.jupyterapp.shell.currentWidget;
          const nb = panel.content;
          nb.model.sharedModel.insertCell(nb.model.cells.length, { cell_type: 'code', source });
          nb.activeCellIndex = nb.model.cells.length - 1;
          return window.jupyterapp.commands.execute('notebook:run-cell');
        }""", source)


def count_of(text):
    """The '12,345 quakes' a strongest() table starts with."""
    m = re.search(r"([\d,]+) quakes", text or "")
    return int(m.group(1).replace(",", "")) if m else None


def main():
    # JupyterLab may autosave the run notebook (outputs and all) and leaves checkpoints:
    # put both back as they were afterwards
    notebook = ROOT / NOTEBOOK
    original = notebook.read_bytes()
    checkpoints = notebook.parent / ".ipynb_checkpoints"
    had_checkpoints = checkpoints.exists()
    port = free_port()
    server = start_server(port)
    print(f"jupyter lab on port {port}")
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=CHROME, headless=True)
            page = browser.new_page(viewport={"width": 1500, "height": 1100})
            errors = []
            page.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/lab/tree/{NOTEBOOK}?token={TOKEN}")
            page.wait_for_function(
                "window.jupyterapp?.shell.currentWidget?.sessionContext?.session?.kernel",
                timeout=120_000)
            lab = Lab(page)
            lab.wait_idle()
            page.evaluate("window.jupyterapp.commands.execute('notebook:run-all-cells')")
            time.sleep(2)
            lab.wait_idle()

            # ---- the map renders with vector tiles
            page.locator(".mapso-map canvas.maplibregl-canvas").first.wait_for(timeout=60_000)
            lab.wait("m.current_zoom is not None", label="the map sent its view")
            lab.wait("m.is_tiled('quakes')", label="render='mvt'")
            n_tiles = lab.wait("len(m._tile_cache)", lambda n: n > 0, label="tiles served")
            print(f"map rendered: zoom {lab.val('m.current_zoom'):.2f}, {n_tiles} vector tiles served")
            for marker in ("quakes · DateTime", "quakes · Magnitude"):
                assert page.get_by_text(marker).count() > 0, f"no control {marker!r}"
            assert page.locator(".mapso-layer-type").count() == 1, "no layer control"
            print("controls rendered beside the map: 2 histograms, the layer control")
            lab.shot("01_loaded")

            # ---- pan: the viewport table follows
            in_view = lab.wait_text('"viewport", render', lambda t: count_of(t) is not None,
                                    label="viewport table")
            n0 = count_of(in_view)
            bounds0 = lab.val("m.bounds_wkt")
            box = lab.map_box()
            cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            # drag west: the view moves east, leaving the coast's quakes out of it
            lab.drag(cx, cy, cx - box["width"] * 0.4, cy)
            lab.wait("m.bounds_wkt", lambda b: b != bounds0, label="pan reached the kernel")
            n1 = count_of(lab.wait_text('"viewport", render',
                                        lambda t: count_of(t) not in (None, n0),
                                        label="viewport table after pan"))
            print(f"pan: quakes in view {n0:,} -> {n1:,}")
            summary = lab.wait_text("m.on_selection(", lambda t: f"{n1:,} quakes in view" in t,
                                    label="on_selection summary agrees")
            print(f"on_selection callback: {summary.strip()!r}")

            # ---- draw a polygon: the polygon table fills
            assert count_of(lab.output_text('"polygons", render')) == 0
            page.locator(".mapbox-gl-draw_polygon").first.click()
            box = lab.map_box()
            pts = [(0.3, 0.3), (0.7, 0.3), (0.7, 0.7), (0.3, 0.7)]
            for fx, fy in pts[:-1]:
                page.mouse.click(box["x"] + box["width"] * fx, box["y"] + box["height"] * fy)
                time.sleep(0.3)
            fx, fy = pts[-1]
            page.mouse.dblclick(box["x"] + box["width"] * fx, box["y"] + box["height"] * fy)
            lab.wait("len(m.drawn_polygons)", lambda n: n == 1, label="polygon reached the kernel")
            n_poly = count_of(lab.wait_text('"polygons", render', lambda t: (count_of(t) or 0) > 0,
                                            label="polygon table"))
            print(f"polygon drawn: {n_poly:,} quakes inside")
            lab.shot("02_polygon")

            # ---- click: the click table follows. Finishing the polygon with a double-click
            # was a click too (on its last vertex), so wait for THIS click's point
            click_expr = "m.new_click is not None and [float(v) for v in m.new_click]"
            time.sleep(2)  # let that click land first
            first = lab.val(click_expr)
            page.mouse.click(box["x"] + box["width"] * 0.15, box["y"] + box["height"] * 0.6)
            lab.wait(click_expr, lambda c: c and c != first, label="click reached the kernel")
            time.sleep(1)
            lng, lat = lab.val(click_expr)
            n_click = lab.val("m.get_clicked_data('quakes').aggregate('count(*)').fetchone()[0]")
            lab.wait_text('"click", render', lambda t: count_of(t) == n_click,
                          label="click table shows the kernel's click selection")
            print(f"click at ({lng:.2f}, {lat:.2f}): {n_click:,} quake(s) within the pick radius")

            # ---- range control: brush the DateTime histogram
            version0 = lab.val("m._tile_versions.get('quakes', 0)")
            before = lab.map_shot()
            overlay = page.locator(".mapso-range .overlay").first
            overlay.scroll_into_view_if_needed()
            ob = overlay.bounding_box()
            y = ob["y"] + ob["height"] / 2
            lab.drag(ob["x"] + ob["width"] * 0.6, y, ob["x"] + ob["width"] * 0.95, y)
            lab.wait("not m.filters['quakes']['quakes_DateTime_range'].is_noop()",
                     label="time brush reached the filter")
            lab.wait("m._tile_versions.get('quakes', 0)", lambda v: v > version0,
                     label="tiles invalidated after the brush")
            n2 = count_of(lab.wait_text('"viewport", render',
                                        lambda t: (count_of(t) or 10**9) < n1,
                                        label="viewport table after the brush"))
            print(f"DateTime brush: tiles v{version0} -> v{lab.val('m._tile_versions[\"quakes\"]')}, "
                  f"quakes in view {n1:,} -> {n2:,}")
            time.sleep(2)
            assert lab.map_shot() != before, "the map did not redraw after the brush"
            lab.shot("03_brushed")

            # ---- layer control: type and opacity
            before = lab.map_shot()
            page.locator(".mapso-layer-type").select_option("heatmap")
            lab.wait("[l['type'] for l in m.m.snapshot()['layers'] if l['id'] == 'quakes_circle_layer']",
                     lambda v: v == ["heatmap"], label="layer type -> heatmap in the widget")
            time.sleep(2)
            assert lab.map_shot() != before, "the map did not redraw as a heatmap"
            print("layer control: circles -> heatmap (widget + map)")
            lab.shot("04_heatmap")
            page.locator(".mapso-layer-type").select_option("circle")
            lab.wait("[l['type'] for l in m.m.snapshot()['layers'] if l['id'] == 'quakes_circle_layer']",
                     lambda v: v == ["circle"], label="layer type back to circle")
            opacity = page.locator(".mapso-layer .mapso-slider input").first
            opacity.fill("0.9")
            opacity.dispatch_event("change")
            lab.wait("m.layers['quakes']['quakes_circle_layer'].properties['opacity']['value']",
                     lambda v: abs(float(v) - 0.9) < 1e-6, label="opacity slider")
            print("layer control: opacity 0.9")

            # ---- render="geojson": the same map, GeoJSON pushed over the comm
            lab.add_cell(
                "g = JupyterMap(height=400, bounds=(-125.0, 32.0, -114.0, 42.1), render='geojson')\n"
                "g.add_data('quakes', str(source), selected_by=['bounds'])\n"
                "g.add_circle_layer('quakes', color_by='Depth', size_by='Magnitude', size=2)\n"
                "g")
            time.sleep(2)
            lab.wait_idle()
            page.locator(".mapso-map canvas.maplibregl-canvas").nth(1).wait_for(timeout=60_000)
            lab.wait("g.current_zoom is not None", label="geojson map sent its view")
            assert not lab.val("g.is_tiled('quakes')")
            upd0 = lab.wait("g.last_source_update.get('quakes')", label="geojson pushed")
            box = lab.map_box(1)
            bounds0 = lab.val("g.bounds_wkt")
            cx, cy = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
            # zoom in twice on the coast (double-clicks), then pan
            for _ in range(2):
                page.mouse.dblclick(box["x"] + box["width"] * 0.25, cy)
                time.sleep(1.5)
            lab.drag(cx, cy, cx - box["width"] * 0.2, cy)
            lab.wait("g.bounds_wkt", lambda b: b != bounds0, label="geojson zoom/pan reached the kernel")
            time.sleep(1)
            n_view = lab.val("len(g.get_data_in_bounds('quakes', full_resolution=True).pl())")
            assert 0 < n_view < 64_081, n_view
            # what the browser was sent: GeoJSON features, not tiles
            n_pushed = lab.val("len(g.m.snapshot()['sources']['quakes_circle_layer']['data']['features'])")
            assert n_pushed > 0 and not lab.val("len(g._tile_cache)")
            print(f"render='geojson': {n_pushed:,} GeoJSON features pushed ({upd0['action']}: "
                  f"{upd0['reason']}); after zooming in and a pan {n_view:,} quakes in view")
            lab.shot("05_geojson")

            serious = [e for e in errors if "favicon" not in e]
            if serious:
                print("browser console errors:\n  " + "\n  ".join(serious[:20]))
            browser.close()
    finally:
        server.terminate()
        server.wait(timeout=20)
        if notebook.read_bytes() != original:
            notebook.write_bytes(original)
        if not had_checkpoints:
            shutil.rmtree(checkpoints, ignore_errors=True)
    print("ALL JUPYTER CHECKS PASSED")


if __name__ == "__main__":
    main()
