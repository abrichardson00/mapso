import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo

    from example_data import BENELUX, dataset
    from mapso.ui.marimo import MarimoMap

    return BENELUX, MarimoMap, dataset, mo


@app.cell(hide_code=True)
def _(mo):
    mo.md("""
    # Line layer — every road in the Benelux

    **4.2 million** road, path and railway segments (~30M vertices) in the Netherlands,
    Belgium and Luxembourg, from [Overture Maps](https://overturemaps.org)'
    transportation theme. The first run downloads the extract (~450 MB, a few minutes) to
    `data/large/`, and mapso builds its zoom pyramid in under a minute. Later runs reuse
    both.

    Zoomed out, each tile draws a simplified, aggregated network: the longest
    segments of each `road_type` per screen bin, with exact counts and summed
    `length_m` behind them. Zoom in and you get every real segment. Filtering on
    `road_type` stays exact at every zoom, because it is a dimension of the
    aggregation (the map is grouped by it).
    """)
    return


@app.cell
def _(BENELUX, MarimoMap, dataset):
    m = MarimoMap(height=600, bounds=BENELUX)
    m.add_data(
        "roads",
        dataset("roads"),
        selected_by=["bounds", "polygon"],
        # 30M line vertices is far past the default input guard, which exists to protect
        # the browser from a giant GeoJSON payload - vector tiles (the default render)
        # only ever send the tiles in view, so opt out of it
        override_big_data_warning=True,
        # keep the built pyramid in temp/roads/, so the next run reuses it
        persist_parquet_files=True,
    )
    m.add_line_layer("roads", colormap="Nizami", color_by="road_type", width=1, opacity=0.7)
    m.add_filter("roads", "road_type", filter_type="multiselect")
    filters_changed = m.filters_changed
    return filters_changed, m


@app.cell
def _(m, mo):
    mo.hstack([m.controls()[("roads", "road_type")], m], widths=[1, 3])
    return


@app.cell
def _(m, mo):
    # the map's view as (west, south, east, north), following every pan and zoom: an
    # entry in docs/gallery.toml takes it as `bounds` to picture this example in the docs
    mo.md(f"View bounds: `{m.view_bounds}`")
    return


@app.cell
def _(filters_changed, m, mo):
    # The network in view, by type: re-runs on every pan/zoom and filter change. With
    # full_resolution=True it is an exact DuckDB aggregate over the real segments in the
    # viewport (millions of them zoomed out), not over the drawn bins.
    filters_changed()
    _by_type = (
        m.get_data_in_bounds("roads", full_resolution=True)
        .aggregate(
            "road_type, count(*) AS segments, round(sum(length_m) / 1000, 1) AS km",
            "road_type",
        )
        .order("km DESC")
        .pl()
    )
    mo.vstack([
        mo.md(f"**{_by_type['km'].sum():,.0f} km** of network in view "
              f"({_by_type['segments'].sum():,} segments)"),
        _by_type,
    ])
    return


@app.cell
def _(m, mo):
    # Draw a polygon (top-right control): the named roads crossing it, longest first
    _selected = m.get_data_in_polygons("roads")
    _roads = (
        _selected.filter("name IS NOT NULL")
        .aggregate(
            "name, any_value(road_type) AS road_type, count(*) AS segments, "
            "round(sum(length_m) / 1000, 2) AS km",
            "name",
        )
        .order("km DESC")
        .limit(25)
        .pl()
    )
    mo.vstack([
        mo.md(f"**{_selected.count('*').fetchone()[0]:,} segments** in the drawn polygon(s)"
              if len(m.drawn_polygons) else
              "_Draw a polygon on the map to list the roads that cross it._"),
        _roads,
    ])
    return


@app.cell
def _(m):
    # render debug: what the last view update did, per source
    m.debug_summary()
    return


if __name__ == "__main__":
    app.run()
