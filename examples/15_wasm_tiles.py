import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
async def _():
    import sys

    import marimo as mo

    WASM = sys.platform == "emscripten"
    if WASM:
        # mapso is not on PyPI: its wheel is served next to this page (see
        # scripts/export_wasm_demo.py). Installed without its dependency list - that names
        # marimo-studio[deno] and friends, which have no Pyodide build and the map doesn't
        # need - so its runtime dependencies are listed here (Pyodide's own builds of the
        # compiled ones).
        import micropip

        await micropip.install([
            "duckdb", "polars", "pyarrow", "shapely", "numpy", "pandas", "matplotlib",
            "geopandas", "traitlets", "anywidget==0.9.19", "maplibre==0.3.5", "pypalettes",
        ])
        await micropip.install(
            str(mo.notebook_location() / "public" / "duckdb_tile_server-0.1.0-py3-none-any.whl"),
            deps=False,
        )
    return WASM, mo


@app.cell
def _(WASM, mo):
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
def _(WASM, mo):
    tiles = mo.notebook_location() / "public" / "tiles" / "events"
    if not WASM and not (tiles / "tileset.json").exists():
        # natively, build the tile set this page shows (the export script does the same)
        from mapso.map import Map
        from mapso.synthetic import clustered_points

        _builder = Map()
        _builder.add_data("events", clustered_points(100_000, clusters=8))
        _builder.export_tiles("events", tiles)
    return (tiles,)


@app.cell
def _(tiles):
    from mapso.ui.marimo import MarimoMap

    m = MarimoMap()  # in WASM the render falls back to GeoJSON (no ST_AsMVT there)
    m.add_tiles("events", str(tiles), selected_by="bounds")
    _ = m.add_layer("events", "circle", properties={"color": {"value": "Hokusai1", "by": "category"}})
    _ = m.add_filter("events", "category", filter_type="multiselect")
    _ = m.add_filter("events", "ts", filter_type="range")
    # a marimo state getter: a cell that references it (by this global name) re-runs on
    # every filter change, whichever view or code made it
    filters_changed = m.filters_changed
    return filters_changed, m


@app.cell
def _(m, mo):
    mo.vstack([*m.controls().values(), m])
    return


@app.cell
def _(filters_changed, m, mo):
    # re-runs on every pan and zoom (it references m) and on every filter change (it
    # references filters_changed) - a plain DuckDB query over the viewport
    filters_changed()
    _in_view = m.get_data_in_bounds("events")
    _by_category = _in_view.aggregate(
        "category, CAST(round(sum(n_geoms_aggregated)) AS BIGINT) AS events", "category"
    ).order("events DESC").pl()
    mo.vstack([mo.md(f"**{int(_by_category['events'].sum()):,} events in view**"), _by_category])
    return


if __name__ == "__main__":
    app.run()
