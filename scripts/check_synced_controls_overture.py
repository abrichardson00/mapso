"""
Browser check for the synced CATEGORY control: drive the notebook and the marimo-studio
view of examples/12_overture.py (live Overture data, needs network) in two headless pages
on ONE marimo session. Clicks categories in each page and asserts the other page's
control, the view's KPI tiles, the all/none buttons and a late-mounting view all agree.

Run (two terminals, or background the server):

    uv run marimo edit examples/12_overture.py --headless --no-token -p 2799
    uv run --with playwright python scripts/check_synced_controls_overture.py 2799 [screenshot_dir]

See scripts/check_synced_controls.py for the Chromium setup (MAPSO_CHROME).
"""

import os
import sys
import time
import urllib.request

from playwright.sync_api import sync_playwright

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 2799
BASE = f"http://127.0.0.1:{PORT}"
CHROME = os.environ.get("MAPSO_CHROME")
FRAME_OF = {}


def wait_for_server(timeout=90):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            urllib.request.urlopen(BASE + "/", timeout=2).read()
            return
        except Exception:
            time.sleep(1)
    raise SystemExit("marimo server did not come up")


def find(page, selector, timeout=240_000):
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


def header(page):
    return find(page, ".mapso-category .mapso-control-value").inner_text().strip()


def row_states(page):
    rows = find(page, ".mapso-category").locator(".mapso-category-row")
    return [("on" in (rows.nth(i).get_attribute("class") or "")) for i in range(rows.count())]


def kpi_places(page):
    """The Studio KPI 'Places' value (first .kpi-value)."""
    return find(page, ".kpis .kpi-value").inner_text().strip()


def kpi_categories(page):
    """The Studio KPI 'Categories' value (second .kpi-value)."""
    return find(page, ".kpis").locator(".kpi-value").nth(1).inner_text().strip()


def wait_until(fn, want, timeout=45, label=""):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        last = fn()
        if last == want:
            return last
        time.sleep(0.5)
    raise AssertionError(f"{label}: wanted {want!r}, last saw {last!r}")


def click_row(page, i):
    row = find(page, ".mapso-category").locator(".mapso-category-row").nth(i)
    row.scroll_into_view_if_needed()
    row.click()


def main():
    wait_for_server()
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME, headless=True)
        ctx = browser.new_context(viewport={"width": 1400, "height": 1000})
        nb = ctx.new_page()
        nb.on("console", lambda m: print("  [nb]", m.text[:200]) if m.type == "error" and "409" not in m.text and "Failed to load resource" not in m.text else None)
        nb.goto(BASE + "/")
        FRAME_OF[nb] = "/_marimo-studio/editor/"
        print("notebook opened; waiting for the category control (Overture build)...")
        find(nb, ".mapso-category .mapso-category-row")
        print("notebook: category control rendered:", header(nb), row_states(nb))

        studio = ctx.new_page()
        studio.on("console", lambda m: print("  [studio]", m.text[:200]) if m.type == "error" and "409" not in m.text and "Failed to load resource" not in m.text else None)
        studio.goto(BASE + "/dashboard/")
        FRAME_OF[studio] = "/_marimo-studio/presentation/"
        find(studio, ".mapso-category .mapso-category-row")
        find(studio, ".kpis .kpi-value")
        t0 = time.time()
        while kpi_places(studio) in ("–", "") and time.time() - t0 < 60:
            time.sleep(0.5)
        print("studio: control rendered:", header(studio), "| KPI places:", kpi_places(studio), "| categories:", kpi_categories(studio))
        assert header(studio) == header(nb)
        n_all = len(row_states(nb))
        places0 = kpi_places(studio)

        # ---- notebook -> studio: untick the first category
        click_row(nb, 0)
        wait_until(lambda: header(nb), f"{n_all - 1} of {n_all}", label="notebook header after click")
        wait_until(lambda: header(studio), f"{n_all - 1} of {n_all}", label="studio follows notebook click")
        wait_until(lambda: row_states(studio)[0], False, label="studio row 0 off")
        wait_until(lambda: kpi_categories(studio), f"{n_all - 1} of {n_all}", label="studio KPI categories")
        t0 = time.time()
        while kpi_places(studio) == places0 and time.time() - t0 < 60:
            time.sleep(0.5)
        places1 = kpi_places(studio)
        print("after notebook click: header", header(studio), "| KPI places", places0, "->", places1)
        assert places1 != places0

        # ---- studio -> notebook: untick the second category in the view
        click_row(studio, 1)
        wait_until(lambda: header(nb), f"{n_all - 2} of {n_all}", label="notebook follows studio click")
        wait_until(lambda: row_states(nb)[1], False, label="notebook row 1 off")
        print("after studio click: notebook header", header(nb), row_states(nb))

        # ---- 'none' in studio, 'all' in the notebook
        btn = find(studio, ".mapso-category .mapso-control-btn").locator("xpath=..").locator("button", has_text="none")
        btn.scroll_into_view_if_needed()
        btn.click()
        wait_until(lambda: header(nb), f"0 of {n_all}", label="notebook follows 'none'")
        btn = find(nb, ".mapso-category .mapso-control-btn").locator("xpath=..").locator("button", has_text="all")
        btn.scroll_into_view_if_needed()
        btn.click()
        wait_until(lambda: header(studio), f"{n_all} of {n_all}", label="studio follows 'all'")
        t0 = time.time()
        while kpi_places(studio) != places0 and time.time() - t0 < 60:
            time.sleep(0.5)
        print("after none/all: studio header", header(studio), "| KPI places back to", kpi_places(studio))
        assert kpi_places(studio) == places0

        # ---- a late-mounting view shows the current state
        click_row(nb, 2)
        wait_until(lambda: header(studio), f"{n_all - 1} of {n_all}", label="studio follows third click")
        late = ctx.new_page()
        late.goto(BASE + "/dashboard/")
        FRAME_OF[late] = "/_marimo-studio/presentation/"
        find(late, ".mapso-category .mapso-category-row")
        wait_until(lambda: header(late), f"{n_all - 1} of {n_all}", label="late view header")
        wait_until(lambda: row_states(late)[2], False, label="late view row 2 off")
        print("late-mounted view shows the current state:", header(late), row_states(late))

        if len(sys.argv) > 2:
            studio.screenshot(path=sys.argv[2] + "/studio12.png")
            nb.screenshot(path=sys.argv[2] + "/notebook12.png")
        browser.close()
    print("ALL CATEGORY SYNC CHECKS PASSED")


if __name__ == "__main__":
    main()
