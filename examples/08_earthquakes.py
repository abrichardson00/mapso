# /// script
# requires-python = ">=3.10,<3.15"
#
# [tool.marimo-studio]
# default = "dashboard"
#
# [tool.marimo-studio.cells]
# ///

import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium", app_title="California earthquakes")


@app.cell
async def imports():
    import sys

    import marimo as mo

    # True in the browser (WebAssembly, on the docs site), False in a local kernel
    WASM = sys.platform == "emscripten"
    # where the docs site serves this notebook's files (the export fills it in)
    PUBLIC_URL = None
    public = PUBLIC_URL or str(mo.notebook_location() / "public")

    if WASM:
        # mapso's wheel from the docs site (scripts/export_wasm_demo.py writes its name).
        # Outside the docs site, `await micropip.install("mapso")`.
        import micropip

        await micropip.install(f"{public}/mapso-0.1.0-py3-none-any.whl")

    from mapso.marimo import Map

    return Map, WASM, mo, public


@app.cell(hide_code=True)
def intro(mo):
    mo.md("""
    # California earthquakes

    64,000 magnitude 2.5+ quakes since 1990 (USGS), sized by magnitude and coloured by
    depth. Drag a range on a histogram to filter, draw a polygon or click a quake to select, and
    restyle the layer in the layer control. The summary at the bottom follows along.

    The controls keep their state in the kernel, so this notebook and the dashboard
    built from it stay in step.
    """)
    return


@app.cell
def build_map(Map, WASM, public):
    m = Map(height=560, bounds=(-125.0, 32.0, -114.0, 42.1))
    if WASM:
        # the browser can't build tiles (no DuckDB spatial extension), so it reads a
        # tile set the docs build made with m.export_tiles
        m.add_tiles("quakes", f"{public}/tiles/quakes", selected_by=["bounds", "polygon", "click"])
    else:
        from example_data import dataset

        m.add_data("quakes", dataset("earthquakes"), selected_by=["bounds", "polygon", "click"])
    return (m,)


@app.cell
def time_filter(m):
    m.add_filter("quakes", "DateTime")
    time_histogram = m.controls()[("quakes", "DateTime")]
    time_histogram
    return (time_histogram,)


@app.cell
def magnitude_filter(m):
    m.add_filter("quakes", "Magnitude", filter_type="range")
    magnitude_histogram = m.controls()[("quakes", "Magnitude")]
    magnitude_histogram
    return (magnitude_histogram,)


@app.cell
def layer_style(m):
    m.add_circle_layer(
        "quakes",
        color_by="Depth",
        colormap=["#adb8b7", "#2c877e"],
        size_by="Magnitude",
        size=2,
        opacity=0.3,
        tooltip=["Place", "DateTime", "Magnitude", "Depth", "MagType", "n_geoms_aggregated"],
    )
    m.layer_control()
    return


@app.cell
def selection_mode(m):
    mode = m.selection_mode_control("quakes", value="viewport", label="Select by")
    mode
    return (mode,)


@app.cell
def map_view(m):
    m
    return


@app.cell
def _(m, mo):
    # the view as (west, south, east, north): docs/gallery.toml's `bounds` for this example
    mo.md(f"View bounds: `{m.view_bounds}`")
    return


@app.cell
def selection(m, magnitude_histogram, mode, time_histogram):
    # every raw quake in the selection, filtered, summed up in SQL (a lazy relation:
    # nothing is read until fetchone); re-runs on map moves, brushes and mode
    selected = m.get_selection("quakes", mode.value).aggregate("""
        count(*) AS count,
        max(Magnitude) AS max_magnitude,
        avg(Magnitude) AS mean_magnitude,
        avg(Depth) AS mean_depth_km,
        min(DateTime) AS first,
        max(DateTime) AS last
    """)
    selected = dict(zip(selected.columns, selected.fetchone()))
    filtered = time_histogram.value is not None or magnitude_histogram.value is not None
    return filtered, selected


@app.cell
def summary(filtered, m, mo, mode, selected):
    # a plain dict: the dashboard reads it as JSON for its summary cards
    total = m.feature_count("quakes")
    n = selected["count"]
    selection_summary = {
        "scope": mode.value,
        "count": n,
        "total": total,
        "share": n / total,
        "filtered": filtered,
        "max_magnitude": selected["max_magnitude"],
        "mean_magnitude": selected["mean_magnitude"],
        "mean_depth_km": selected["mean_depth_km"],
        "first": selected["first"].isoformat() if n else None,
        "last": selected["last"].isoformat() if n else None,
    }
    mo.md(f"**{n:,}** of {total:,} quakes in the **{mode.value}** selection")
    return


if __name__ == "__main__":
    app.run()
