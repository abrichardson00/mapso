import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo
    from mapso import synthetic
    from mapso.ui.marimo import MarimoMap

    return MarimoMap, mo, synthetic


@app.cell
def _(mo):
    mo.md("""
    # Vector tiles (`render="mvt"`)

    The same data drawn two ways. **Vector tiles** (the default, `render="mvt"`) let
    the browser ask for each map tile it needs; DuckDB encodes the tile (`ST_AsMVT`) and sends it back over
    the widget, with no tile server involved. MapLibre caches the tiles, so panning
    over ground you've already seen costs nothing. **GeoJSON** (`render="geojson"`, the
    default where DuckDB's spatial extension is missing, e.g. in WebAssembly) pushes the
    viewport's features to the browser after each move instead.

    Use the category control to filter: the tiled map refetches its tiles under the
    new filter.
    """)
    return


@app.cell
def _(synthetic):
    data = synthetic.clustered_points(n=300_000, clusters=8)
    return (data,)


@app.cell
def _(MarimoMap, data):
    tiled = MarimoMap(render="mvt")
    tiled.add_data("pts", data, selected_by="bounds")
    _ = tiled.add_layer("pts", "circle")
    _ = tiled.add_filter("pts", "category", filter_type="multiselect")
    filters_changed = tiled.filters_changed
    return filters_changed, tiled


@app.cell
def _(MarimoMap, data):
    geojson = MarimoMap(render="geojson")
    geojson.add_data("pts", data, selected_by="bounds")
    _ = geojson.add_layer("pts", "circle")
    return (geojson,)


@app.cell
def _(mo, tiled):
    mo.vstack([mo.md("### Vector tiles"), *tiled.controls().values(), tiled])
    return


@app.cell
def _(mo, tiled):
    # the map's view as (west, south, east, north), following every pan and zoom: an
    # entry in docs/gallery.toml takes it as `bounds` to picture this example in the docs
    mo.md(f"View bounds: `{tiled.view_bounds}`")
    return


@app.cell
def _(filters_changed, tiled):
    # the points in view by category - re-runs on every pan/zoom and filter change. The
    # viewport selection works the same on a tiled map: it is a query, not a render.
    filters_changed()
    tiled.get_data_in_bounds("pts", full_resolution=True).aggregate(
        "category, count(*) AS points", "category"
    ).order("category").pl()
    return


@app.cell
def _(tiled):
    # re-runs on every pan/zoom: what the tiled map did, and how many tiles Python holds
    tiled.debug_summary()
    return


@app.cell
def _(geojson, mo):
    mo.vstack([mo.md("### GeoJSON (for comparison)"), geojson])
    return


if __name__ == "__main__":
    app.run()
