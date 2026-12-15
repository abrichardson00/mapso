import marimo

__generated_with = "0.24.0"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo
    from mapso.ui.marimo import MarimoMap, filter_options
    from mapso import synthetic

    return MarimoMap, filter_options, mo, synthetic


@app.cell
def _(mo):
    mo.md("""
    # Time filtering

    A dataset with a high-cardinality `ts` timestamp column. The timestamp is scanned
    automatically and exposed as a **range filter** — the brushable histogram on the left,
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
def _(MarimoMap, synthetic):
    m = MarimoMap()
    # a large timestamped dataset: aggregated into a zoom pyramid spilled to parquet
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
    # `m` IS the reactive map widget; filter_options gives the controls + a change signal
    filters, filters_changed = filter_options(m)
    return filters, filters_changed


@app.cell
def _(m, mo):
    # the map's view as (west, south, east, north), following every pan and zoom: an
    # entry in docs/gallery.toml takes it as `bounds` to picture this example in the docs
    mo.md(f"View bounds: `{m.view_bounds}`")
    return


@app.cell
def _(filters, m, mo):
    # brush the histogram to filter by time; the map refetches immediately
    mo.hstack([filters, m], widths=[1, 2])
    return


@app.cell
def _(filters_changed, m):
    # re-runs on map pan/zoom/draw (references the reactive `m`) AND on filter changes
    # (calls `filters_changed()`) - no show()/widget handle needed
    filters_changed()
    len(m.get_data_in_polygons("events").pl())
    return


@app.cell
def _(m):
    # live preview of the BOUNDS selection: the (aggregated) data in the current
    # viewport, first 10 rows as a polars dataframe. Re-runs on every pan/zoom.
    m.get_data_in_bounds("events", full_resolution=False).limit(10).pl()
    return


@app.cell
def _(m):
    # live preview of the POLYGON selection (full-resolution): draw + select a polygon
    # (top-right control) to pull the underlying events inside it, first 10 rows.
    m.get_data_in_selected_polygons("events").limit(10).pl()
    return


@app.cell
def _(m):
    # render-cache debug: per-source regime, what the last view update did (refetch /
    # skipped / world-cache push) and why, the buffered bounds, and world-cache freshness.
    m.debug_summary()
    return


if __name__ == "__main__":
    app.run()
