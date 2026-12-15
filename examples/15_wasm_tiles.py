import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
async def setup():
    import sys

    import marimo as mo

    WASM = sys.platform == "emscripten"
    # where public/ (the tile set) is served from. In a marimo-studio WASM view
    # notebook_location() is a data: URL, so scripts/export_wasm_demo.py writes it in.
    PUBLIC_URL = None
    public = PUBLIC_URL or str(mo.notebook_location() / "public")
    if WASM:
        if public.startswith("data:"):
            raise RuntimeError(
                "this notebook can't find its public/ folder: set PUBLIC_URL to the URL it "
                "is served at (scripts/build_docs.py does, for the Studio view)"
            )
        # mapso from PyPI
        import micropip

        await micropip.install("mapso")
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
        from mapso import Map as _Map
        from mapso.synthetic import clustered_points

        _builder = _Map()
        _builder.add_data("events", clustered_points(100_000, clusters=8))
        _builder.export_tiles("events", tiles)
    return (tiles,)


@app.cell
def build_map(tiles):
    from mapso.marimo import Map

    m = Map()  # in WASM the render falls back to GeoJSON (no ST_AsMVT there)
    m.add_tiles("events", tiles, selected_by="bounds")
    _ = m.add_layer("events", "circle", properties={"color": {"value": "Hokusai1", "by": "category"}})
    _ = m.add_filter("events", "category", filter_type="multiselect")
    _ = m.add_filter("events", "ts", filter_type="range")
    # a cell that references this global name re-runs on every filter change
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
    # the view as (west, south, east, north): docs/gallery.toml's `bounds` for this example
    mo.md(f"View bounds: `{m.view_bounds}`")
    return


@app.cell
def in_view(filters_changed, m, mo):
    # re-runs on every pan, zoom and filter change
    filters_changed()
    _by_category = m.get_data_in_bounds("events", full_resolution=False).aggregate(
        "category, CAST(round(sum(n_geoms_aggregated)) AS BIGINT) AS events", "category"
    ).order("events DESC").pl()
    _in_view = int(_by_category["events"].sum())
    mo.vstack([mo.md(f"**{_in_view:,} events in view**"), _by_category])
    return


if __name__ == "__main__":
    app.run()
