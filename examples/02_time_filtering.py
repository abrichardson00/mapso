import marimo

__generated_with = "0.24.0"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo
    from mapso.marimo import Map, filter_options
    from mapso import synthetic

    return Map, filter_options, mo, synthetic


@app.cell
def _(mo):
    mo.md("""
    # Time filtering

    A dataset with a high-cardinality `ts` timestamp column. The timestamp is scanned
    automatically and exposed as a **range filter** — the histogram on the left, where you drag a range,
    a synced control whose state is the map's filter (it shows the same in every view of
    this notebook). Drag it to filter the points by time and watch them appear/disappear
    on the map; the coloured bars re-count for the current viewport.

    Reactivity note: the `m` object is itself the reactive map widget — display it directly,
    and a cell calling `m.get_data_in_polygons(...)` re-runs on every pan/zoom/draw.
    `filter_options` also returns a `filters_changed` signal — call it in that same cell to
    also re-run whenever a filter changes.
    """)
    return


@app.cell
def _(Map, synthetic):
    m = Map()
    # 6 million timestamped points, aggregated into a zoom pyramid
    m.add_data(
        "events",
        synthetic.timestamped_points(n=6_000_000, span_hours=24 * 120, bbox=(-10, 35, 30, 65)),
        selected_by=["bounds", "polygon"],
    )
    m.add_layer("events", "circle")
    m.add_filter("events", "ts")  # range filter on the timestamp column
    return (m,)


@app.cell
def _(filter_options, m):
    # the filter controls, and a signal that fires on every filter change
    filters, filters_changed = filter_options(m)
    return filters, filters_changed


@app.cell
def _(m, mo):
    # the view as (west, south, east, north): docs/gallery.toml's `bounds` for this example
    mo.md(f"View bounds: `{m.view_bounds}`")
    return


@app.cell
def _(filters, m, mo):
    # drag a range on the histogram to filter by time; the map refetches immediately
    mo.hstack([filters, m], widths=[1, 2])
    return


@app.cell
def _(filters_changed, m):
    # re-runs on pan/zoom/draw (it references `m`) and on filter changes
    filters_changed()
    len(m.get_data_in_polygons("events").pl())
    return


@app.cell
def _(m):
    # the aggregated data in the current viewport, first 10 rows; re-runs on pan/zoom
    m.get_data_in_bounds("events", full_resolution=False).limit(10).pl()
    return


@app.cell
def _(m):
    # draw a polygon (top-right control) to see the raw events inside it, first 10 rows
    m.get_data_in_polygons("events").limit(10).pl()
    return


if __name__ == "__main__":
    app.run()
