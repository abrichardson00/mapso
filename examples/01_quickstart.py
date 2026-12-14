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
    # Quickstart

    `add_data` + a layer, then a filter and a selection: the whole API in one map.
    Synthetic data, so nothing to download. Simplification is automatic: zoomed out
    the points are binned, zoomed in they are the real rows.

    - click categories in the control to **filter** the map;
    - **pan/zoom**: the table below counts what is in view;
    - **draw a polygon** (top-right control) to pull out the rows inside it.
    """)
    return


@app.cell
def _(MarimoMap, synthetic):
    m = MarimoMap(height=480)
    m.add_data("points", synthetic.clustered_points(n=200_000, clusters=8),
               selected_by=["bounds", "polygon"])
    m.add_circle_layer("points", colormap="Hokusai1", color_by="category", size=3)
    m.add_filter("points", "category", filter_type="multiselect")
    # a marimo state getter: a cell that references it (by this global name) re-runs on
    # every filter change
    filters_changed = m.filters_changed
    return filters_changed, m


@app.cell
def _(m, mo):
    mo.hstack([m.controls()[("points", "category")], m], widths=[1, 3])
    return


@app.cell
def _(m, mo):
    # the map's view as (west, south, east, north), following every pan and zoom: an
    # entry in docs/gallery.toml takes it as `bounds` to picture this example in the docs
    mo.md(f"View bounds: `{m.view_bounds}`")
    return


@app.cell
def _(filters_changed, m):
    # re-runs on every pan/zoom (it references m) and filter change: the exact rows in
    # view, as a DuckDB relation - aggregated here, materialised with .pl()
    filters_changed()
    m.get_data_in_bounds("points", full_resolution=True).aggregate(
        "category, count(*) AS points, round(avg(value), 2) AS mean_value", "category"
    ).order("category").pl()
    return


@app.cell
def _(m):
    # the rows inside the drawn polygon(s) (re-runs on every draw)
    m.get_data_in_polygons("points").limit(20).pl()
    return


@app.cell
def _(mo):
    mo.md("""
    ## Dataset variations

    Each synthetic dataset type in its own map, with the generic `add_layer`.
    """)
    return


@app.cell
def _(MarimoMap, synthetic):
    def make_map(df, layer_type):
        _m = MarimoMap(height=320)
        _m.add_data("d", df, selected_by=["polygon", "bounds"])
        _m.add_layer("d", layer_type)
        return _m  # the map is itself the reactive widget

    maps = {
        "Uniform points (Europe)": make_map(synthetic.uniform_points(n=40000, bbox=(-10, 35, 30, 65)), "circle"),
        "Grid polygons": make_map(synthetic.grid_polygons(nx=18, ny=12), "fill"),
        "Lines": make_map(synthetic.lines(n=40000), "line"),
    }
    return (maps,)


@app.cell
def _(maps, mo):
    mo.vstack([mo.vstack([mo.md(f"### {name}"), widget]) for name, widget in maps.items()])
    return


if __name__ == "__main__":
    app.run()
