import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo

    from mapso.ui.marimo import MarimoMap

    # USGS's live feed: every M2.5+ earthquake worldwide in the past 30 days, as
    # GeoJSON, updated every minute. https://earthquake.usgs.gov/earthquakes/feed/
    FEED = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_month.geojson"
    return FEED, MarimoMap, mo


@app.cell
def _(mo):
    mo.md("""
    # A live feed, straight from its URL

    Nothing is downloaded by hand: `add_data` takes a SQL query over the feed's URL, and
    DuckDB reads it (GDAL's GeoJSON driver, over HTTP). The query also turns the feed's
    epoch milliseconds into a timestamp and keeps a few columns.

    **Refresh** re-reads the feed and rebuilds the map only if it changed: the source's
    fingerprint is a hash of the rows the query returns.
    """)
    return


@app.cell
def _(FEED, MarimoMap):
    m = MarimoMap(height=520, bounds=(-170, -55, 170, 70), globe=False)
    m.add_data(
        "quakes",
        f"""
        SELECT title, mag, magType, type, url,
               make_timestamp(time::BIGINT * 1000) AS time,
               ST_Z(geom) AS depth_km,
               ST_Force2D(geom) AS geom
        FROM ST_Read('{FEED}')
        """,
        selected_by=["bounds", "click"],
    )
    m.add_circle_layer("quakes", colormap="Hokusai1", color_by="depth_km", size_by="mag",
                       opacity=0.8, tooltip=["title", "time", "depth_km"])
    m.add_filter("quakes", "mag", filter_type="range")
    m.add_filter("quakes", "time", filter_type="range")
    filters_changed = m.filters_changed
    return filters_changed, m


@app.cell
def _(mo):
    refresh = mo.ui.button(label="Refresh from USGS", value=0, on_click=lambda n: n + 1)
    return (refresh,)


@app.cell
def _(m, mo, refresh):
    _rebuilt = m.refresh("quakes") if refresh.value else False
    _controls = m.controls()
    mo.hstack([
        mo.vstack([
            refresh,
            mo.md("_rebuilt: the feed had changed_" if _rebuilt else ""),
            _controls[("quakes", "mag")],
            _controls[("quakes", "time")],
        ]),
        m,
    ], widths=[1, 2])
    return


@app.cell
def _(m, mo):
    # the map's view as (west, south, east, north), following every pan and zoom: an
    # entry in docs/gallery.toml takes it as `bounds` to picture this example in the docs
    mo.md(f"View bounds: `{m.view_bounds}`")
    return


@app.cell
def _(filters_changed, m, mo):
    # the largest quakes in view, under the filters; re-runs on pan, zoom and brush
    filters_changed()
    _top = (m.get_data_in_bounds("quakes", full_resolution=True)
            .project("title, mag, depth_km, time").order("mag DESC").limit(10).pl())
    mo.vstack([mo.md("**Largest in view**"), _top])
    return


@app.cell
def _(m, mo):
    _hit = m.get_clicked_data("quakes").project("title, mag, time, url").limit(1).pl() \
        if m.new_click is not None else None
    (mo.md(f"[{_hit['title'][0]}]({_hit['url'][0]}) at {_hit['time'][0]} UTC")
     if _hit is not None and len(_hit) else mo.md("_Click a quake for its USGS page._"))
    return


if __name__ == "__main__":
    app.run()
