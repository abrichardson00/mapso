import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
async def setup():
    import sys

    import marimo as mo

    WASM = sys.platform == "emscripten"
    # Where this notebook's public/ folder (the mapso wheel, the tile set) is served from.
    # Natively it is the folder next to the notebook. In a plain WASM export
    # (`marimo export html-wasm`) it sits next to the page, and notebook_location() is the
    # page's URL. In a marimo-studio WASM view the notebook runs in a worker started from a
    # data: URL, so notebook_location() is that data: URL and public/ can't be reached
    # from it: scripts/export_wasm_demo.py writes the absolute URL here when it exports one
    # (as it does for 08_earthquakes).
    PUBLIC_URL = None
    public = PUBLIC_URL or str(mo.notebook_location() / "public")
    if WASM:
        if public.startswith("data:"):
            raise RuntimeError(
                "this notebook can't find its public/ folder: set PUBLIC_URL to the URL it "
                "is served at (scripts/build_docs.py does, for the Studio view)"
            )
        # mapso is not on PyPI: its wheel is served from public/ (see
        # scripts/export_wasm_demo.py). Installed without its dependency list - that names
        # marimo-studio[deno] and friends, which have no Pyodide build and the map doesn't
        # need - so its runtime dependencies are listed here (Pyodide's own builds of the
        # compiled ones).
        import micropip

        await micropip.install([
            "duckdb", "polars", "pyarrow", "shapely", "numpy", "pandas", "matplotlib",
            "geopandas", "traitlets", "anywidget==0.9.19", "maplibre==0.3.5", "pypalettes",
            "fsspec",  # range reads of the tile set (mapso.map.range_fs)
        ])
        await micropip.install(f"{public}/mapso-0.1.0-py3-none-any.whl", deps=False)
    return WASM, mo, public


@app.cell
def intro(WASM, mo):
    mo.md(f"""
    # A mapso map {"in WebAssembly" if WASM else "from a tile set"}

    {"Everything on this page runs in your browser: Python (Pyodide), DuckDB, and mapso." if WASM else ""}
    The tiles were built ahead of time with `Map.export_tiles`, because building
    needs DuckDB's spatial extension, which Pyodide doesn't have yet. Reading them back
    with `Map.add_tiles` needs none of it.

    Pan and zoom, and filter with the controls: each zoom reads its own pyramid level,
    and the filters and counts run as DuckDB SQL, here in the page.
    """)
    return


@app.cell
def tile_set(WASM, public):
    import os

    tiles = f"{public}/tiles/events"
    if not WASM and not os.path.exists(f"{tiles}/tileset.json"):
        # natively, build the tile set this page shows (the export script does the same)
        from mapso.map import Map
        from mapso.synthetic import clustered_points

        _builder = Map()
        _builder.add_data("events", clustered_points(100_000, clusters=8))
        _builder.export_tiles("events", tiles)
    return (tiles,)


@app.cell
def build_map(tiles):
    from mapso.ui.marimo import MarimoMap

    m = MarimoMap()  # in WASM the render falls back to GeoJSON (no ST_AsMVT there)
    m.add_tiles("events", tiles, selected_by="bounds")
    _ = m.add_layer("events", "circle", properties={"color": {"value": "Hokusai1", "by": "category"}})
    _ = m.add_filter("events", "category", filter_type="multiselect")
    _ = m.add_filter("events", "ts", filter_type="range")
    # a marimo state getter: a cell that references it (by this global name) re-runs on
    # every filter change, whichever view or code made it
    filters_changed = m.filters_changed
    return filters_changed, m


@app.cell
def controls(m, mo):
    mo.vstack(list(m.controls().values()))
    return


@app.cell
def events_map(m):
    m
    return


@app.cell
def _(m, mo):
    # the map's view as (west, south, east, north), following every pan and zoom: an
    # entry in docs/gallery.toml takes it as `bounds` to picture this example in the docs
    mo.md(f"View bounds: `{m.view_bounds}`")
    return


@app.cell
def in_view(filters_changed, m, mo):
    # re-runs on every pan and zoom (it references m) and on every filter change (it
    # references filters_changed) - a plain DuckDB query over the viewport
    filters_changed()
    _by_category = m.get_data_in_bounds("events", full_resolution=False).aggregate(
        "category, CAST(round(sum(n_geoms_aggregated)) AS BIGINT) AS events", "category"
    ).order("events DESC").pl()
    _in_view = int(_by_category["events"].sum())
    mo.vstack([mo.md(f"**{_in_view:,} events in view**"), _by_category])
    return


if __name__ == "__main__":
    app.run()
