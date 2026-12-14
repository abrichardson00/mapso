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
        # mapso isn't on PyPI yet: install its wheel from the site. Its dependencies
        # resolve as with pip: Pyodide's builds of the compiled ones, PyPI for the rest.
        import micropip

        await micropip.install(f"{public}/mapso-0.1.0-py3-none-any.whl")

    from mapso.ui.marimo import MarimoMap

    return MarimoMap, WASM, mo, public


@app.cell(hide_code=True)
def intro(mo):
    mo.md("""
    # California earthquakes

    64,000 magnitude 2.5+ quakes since 1990 (USGS), sized by magnitude and coloured by
    depth. Brush a histogram to filter, draw a polygon or click a quake to select, and
    restyle the layer in the layer control. The summary at the bottom follows along.

    The controls keep their state in the kernel, so this notebook and the dashboard
    built from it stay in step.
    """)
    return


@app.cell
def build_map(MarimoMap, WASM, public):
    m = MarimoMap(height=560, bounds=(-125.0, 32.0, -114.0, 42.1))
    if WASM:
        # the browser can't build tiles (no DuckDB spatial extension), so it reads the
        # ones the docs build made from the same file with m.export_tiles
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
    # the map's view as (west, south, east, north), following every pan and zoom: an
    # entry in docs/gallery.toml takes it as `bounds` to picture this example in the docs
    mo.md(f"View bounds: `{m.view_bounds}`")
    return


@app.cell
def selection(m, magnitude_histogram, mode, time_histogram):
    # re-runs when the map moves (it references m), a histogram is brushed or the mode
    # changes. Every raw quake in the selection, with the filters applied.
    selected = m.get_selection("quakes", mode.value).pl()
    filtered = time_histogram.value is not None or magnitude_histogram.value is not None
    return filtered, selected


@app.cell
def summary(filtered, m, mo, mode, selected):
    # a plain dict: the dashboard reads it as JSON for its summary cards
    total = m.feature_count("quakes")
    n = len(selected)
    selection_summary = {
        "scope": mode.value,
        "count": n,
        "total": total,
        "share": n / total,
        "filtered": filtered,
        "max_magnitude": selected["Magnitude"].max() if n else None,
        "mean_magnitude": selected["Magnitude"].mean() if n else None,
        "mean_depth_km": selected["Depth"].mean() if n else None,
        "first": selected["DateTime"].min().isoformat() if n else None,
        "last": selected["DateTime"].max().isoformat() if n else None,
    }
    mo.md(f"**{n:,}** of {total:,} quakes in the **{mode.value}** selection")
    return


if __name__ == "__main__":
    app.run()
