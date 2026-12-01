"""
Browser check for the synced controls: drive the notebook and the marimo-studio view of
examples/08_earthquakes.py in two headless pages on ONE marimo session and assert the
brush, the selection-mode select and the kernel's selection count agree in BOTH
directions, and that a view mounting later shows the current state.

Run (two terminals, or background the server):

    uv run marimo edit examples/08_earthquakes.py --headless --no-token -p 2799
    uv run --with playwright python scripts/check_synced_controls.py 2799 [screenshot_dir]

Playwright needs a Chromium: it uses its own download when installed
(`uv run --with playwright playwright install chromium`), or set MAPSO_CHROME to an
existing binary, e.g. ~/.cache/ms-playwright/chromium-*/chrome-linux64/chrome.
Kill the server afterwards with `fuser -k 2799/tcp` (not `pkill -f`).
"""

import os
import re
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 2799
BASE = f"http://127.0.0.1:{PORT}"
CHROME = os.environ.get("MAPSO_CHROME")


def wait_for_server(timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            urllib.request.urlopen(BASE + "/", timeout=2).read()
            return
        except Exception:
            time.sleep(1)
    raise SystemExit("marimo server did not come up")


FRAME_OF = {}  # page -> url fragment of the frame that holds the notebook's cells


def find(page, selector, timeout=120_000):
    """A locator for `selector` in the page's cell-bearing frame: the marimo editor frame
    for the notebook page, the Studio presentation frame for a view page."""
    want = FRAME_OF.get(page, "")
    t0 = time.time()
    while (time.time() - t0) * 1000 < timeout:
        for frame in page.frames:
            if want and want not in frame.url:
                continue
            try:
                loc = frame.locator(selector)
                if loc.count() > 0:
                    return loc.first
            except Exception:
                pass
        time.sleep(0.5)
    raise AssertionError(f"{selector} not found in {page.url} (frames: {[f.url[:60] for f in page.frames]})")


def value_text(page):
    return find(page, ".mapso-range .mapso-control-value").inner_text().strip()


def summary_count(page):
    """The 'N of M quakes' line (kernel-computed, so it must agree everywhere)."""
    t0 = time.time()
    while time.time() - t0 < 60:
        for frame in page.frames:
            try:
                txt = frame.locator("body").inner_text()
            except Exception:
                continue
            m = re.search(r"([\d,]+)\s+of\s+([\d,]+)\s+quakes", txt)
            if m:
                return m.group(1)
        time.sleep(0.5)
    return None


def wait_until(fn, want, timeout=30, label=""):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        last = fn()
        if last == want:
            return last
        time.sleep(0.5)
    raise AssertionError(f"{label}: wanted {want!r}, last saw {last!r}")


def drag_brush(page, f0, f1):
    """Drag across the histogram from fraction f0 to f1 of its width."""
    overlay = find(page, ".mapso-range .overlay")
    overlay.scroll_into_view_if_needed()
    time.sleep(0.3)
    box = overlay.bounding_box()
    y = box["y"] + box["height"] / 2
    x0, x1 = box["x"] + box["width"] * f0, box["x"] + box["width"] * f1
    page.mouse.move(x0, y)
    page.mouse.down()
    for i in range(1, 11):
        page.mouse.move(x0 + (x1 - x0) * i / 10, y)
    page.mouse.up()


def main():
    wait_for_server()
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True)  # None -> playwright's own
        ctx = browser.new_context(viewport={"width": 1400, "height": 1000})
        nb = ctx.new_page()
        nb.on("console", lambda m: print("  [nb console]", m.type, m.text) if m.type in ("error",) else None)
        nb.goto(BASE + "/")
        FRAME_OF[nb] = "/_marimo-studio/editor/"
        print("notebook opened; waiting for the range control to render (data build)...")
        find(nb, ".mapso-range .overlay")
        find(nb, ".mapso-select select")
        print("notebook: range control + select rendered")

        studio = ctx.new_page()
        studio.on("console", lambda m: print("  [studio console]", m.type, m.text) if m.type in ("error",) else None)
        studio.goto(BASE + "/dashboard/")
        FRAME_OF[studio] = "/_marimo-studio/presentation/"
        print("studio view opened; waiting for the controls...")
        find(studio, ".mapso-range .overlay")
        find(studio, ".mapso-select select")
        print("studio: range control + select rendered")

        n0 = summary_count(nb)
        print("initial selection count (notebook):", n0)
        assert n0 is not None

        # ---- notebook -> studio: brush in the notebook, the studio view must show it
        drag_brush(nb, 0.2, 0.5)
        time.sleep(0.5)
        nb_value = value_text(nb)
        print("notebook brushed:", nb_value)
        if find(nb, ".mapso-range", timeout=1000).locator(".brush .body").count() != 1:
            nb.screenshot(path=sys.argv[2] + "/fail_nb.png")
            box = find(nb, ".mapso-range .overlay").bounding_box()
            raise AssertionError(f"no brush after drag; overlay box {box}")
        wait_until(lambda: value_text(studio), nb_value, label="studio follows notebook brush")
        assert find(studio, ".mapso-range").locator(".brush .body").count() == 1
        print("studio shows the same brush:", value_text(studio))
        # the kernel numbers: both pages must agree and differ from before
        a = wait_until(lambda: summary_count(nb) != n0, True, timeout=60, label="count changes after brush") and summary_count(nb)
        print("after brush, count notebook:", a, "(was", n0, ")")

        # ---- studio -> notebook: brush a different range in the studio view
        drag_brush(studio, 0.6, 0.9)
        time.sleep(0.5)
        st_value = value_text(studio)
        print("studio brushed:", st_value)
        assert st_value != nb_value
        wait_until(lambda: value_text(nb), st_value, label="notebook follows studio brush")
        print("notebook shows the same brush:", value_text(nb))
        wait_until(lambda: summary_count(nb) not in (a, n0), True, timeout=60, label="count changes after studio brush")
        print("after studio brush, count notebook:", summary_count(nb))

        # ---- clear from studio: no brush anywhere, counts back to the start
        btn = find(studio, ".mapso-range .mapso-control-btn")
        btn.scroll_into_view_if_needed()
        btn.click()
        wait_until(lambda: find(nb, ".mapso-range").locator(".brush .body").count(), 0, label="notebook brush cleared")
        t0 = time.time()
        while time.time() - t0 < 60 and summary_count(nb) != n0:
            time.sleep(0.5)
        print("after clear, count notebook:", summary_count(nb))
        assert summary_count(nb) == n0

        # ---- the synced select: change the mode in studio, the notebook follows
        find(studio, ".mapso-select select").select_option(index=1)
        wait_until(lambda: find(nb, ".mapso-select select").input_value(), "1", label="notebook select follows")
        print("select synced: studio -> notebook (viewport)")
        find(nb, ".mapso-select select").select_option(index=0)
        wait_until(lambda: find(studio, ".mapso-select select").input_value(), "0", label="studio select follows")
        print("select synced: notebook -> studio (auto)")

        # ---- a late-mounting view shows the current state
        drag_brush(nb, 0.3, 0.4)
        nb_value = value_text(nb)
        late = ctx.new_page()
        late.goto(BASE + "/dashboard/")
        FRAME_OF[late] = "/_marimo-studio/presentation/"
        find(late, ".mapso-range .overlay")
        wait_until(lambda: value_text(late), nb_value, label="late view shows the current brush")
        assert find(late, ".mapso-range").locator(".brush .body").count() == 1
        print("late-mounted studio view shows the current brush:", value_text(late))

        nb.screenshot(path=sys.argv[2] + "/notebook.png", full_page=False) if len(sys.argv) > 2 else None
        studio.screenshot(path=sys.argv[2] + "/studio.png", full_page=False) if len(sys.argv) > 2 else None
        browser.close()
    print("ALL SYNC CHECKS PASSED")


if __name__ == "__main__":
    main()
