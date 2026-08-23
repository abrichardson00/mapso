import marimo

__generated_with = "0.24.0"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo
    from map_package.ui.marimo import MarimoMap, filter_options
    from map_package.map.simplification import NoSimplification, DensityPolicy
    from map_package import synthetic

    return DensityPolicy, MarimoMap, filter_options, mo, synthetic


@app.cell
def _(mo):
    mo.md("""
    # Time filtering

    A dataset with a high-cardinality `ts` timestamp column. The timestamp is scanned
    automatically and exposed as a **range filter** — the histogram slider on the left.
    Drag it to filter the points by time and watch them appear/disappear on the map.
    """)
    return


@app.cell
def _(DensityPolicy, MarimoMap, synthetic):
    m = MarimoMap()
    # rendered in full so you can watch individual points appear/disappear as you drag
    # the time slider; ts spans 120 days over Europe
    m.add_data(
        "events",
        synthetic.timestamped_points(n=600000, span_hours=24 * 120, bbox=(-10, 35, 30, 65)),
        selected_by=["bounds", "polygon"],
        storage='cube_parquet',
        simplification=DensityPolicy()
        # simplification=NoSimplification(),
    )
    m.add_layer("events", "circle")
    m.add_filter("events", "ts")  # range filter on the timestamp column
    return (m,)


@app.cell
def _(filter_options, m):
    widget = m.show()
    filters = filter_options(m)  # a ready-to-render accordion of range charts
    return filters, widget


@app.cell
def _(filters, mo, widget):
    # brush the histogram to filter by time; the map refetches immediately
    mo.hstack([filters, widget], widths=[1, 2])
    return


@app.cell
def _(m, widget):
    widget  # widget refreshes on map updates, so putting in this cell means the data-fetch gets rerun when appropriate
    m.get_data_in_polygons()['events']
    return


@app.cell
def _(widget):
    widget.value['view_state']
    return


if __name__ == "__main__":
    app.run()
