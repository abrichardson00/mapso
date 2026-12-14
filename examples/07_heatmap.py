import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo

    from example_data import dataset
    from mapso.ui.marimo import MarimoMap

    return MarimoMap, dataset, mo


@app.cell
def _(mo):
    mo.md("""
    # Heatmap layer — California seismicity

    ~64k events of magnitude 2.5+ since 1990 from the
    [USGS catalogue](https://earthquake.usgs.gov/fdsnws/event/1/), weighted by magnitude.
    The catalogue also records quarry blasts and explosions: untick `earthquake` in the
    `EventType` control to see where they cluster.
    `data/california_earthquakes.parquet` is committed with the repo.
    """)
    return


@app.cell
def _(MarimoMap, dataset):
    CALIFORNIA = (-125.0, 32.0, -114.0, 42.1)
    m = MarimoMap(height=560, bounds=CALIFORNIA)
    m.add_data("quakes", dataset("earthquakes"), selected_by=["bounds", "polygon"])
    m.add_heatmap_layer("quakes", colormap="Sunset2", weight_by="Magnitude", size=20)
    m.add_filter("quakes", "EventType", filter_type="multiselect")
    m.add_filter("quakes", "Magnitude", filter_type="range")
    filters_changed = m.filters_changed
    return filters_changed, m


@app.cell
def _(m, mo):
    mo.hstack([mo.vstack(list(m.controls().values())), m], widths=[1, 3])
    return


@app.cell
def _(m, mo):
    # the map's view as (west, south, east, north), following every pan and zoom: an
    # entry in docs/gallery.toml takes it as `bounds` to picture this example in the docs
    mo.md(f"View bounds: `{m.view_bounds}`")
    return


@app.cell
def _(filters_changed, m, mo):
    # events in view by type (exact, honouring the filters); re-runs on pan/zoom/filter
    filters_changed()
    _by_type = (
        m.get_data_in_bounds("quakes", full_resolution=True)
        .aggregate("EventType, count(*) AS events, round(max(Magnitude), 1) AS max_magnitude",
                   "EventType")
        .order("events DESC")
        .pl()
    )
    mo.vstack([mo.md(f"**{_by_type['events'].sum():,} events in view**"), _by_type])
    return


@app.cell
def _(m, mo):
    # draw a polygon: the strongest events inside it
    _selected = m.get_data_in_polygons("quakes")
    mo.vstack([
        mo.md(f"**{_selected.count('*').fetchone()[0]:,} events in the drawn polygon(s)** — strongest first"
              if len(m.drawn_polygons) else
              "_Draw a polygon on the map to list the events inside it._"),
        _selected.project("DateTime, Magnitude, Depth, EventType, Place")
        .order("Magnitude DESC").limit(20).pl(),
    ])
    return


@app.cell
def _(m):
    # render debug: what the last view update did, per source
    m.debug_summary()
    return


if __name__ == "__main__":
    app.run()
