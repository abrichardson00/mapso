import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo

    from example_data import AIS_DAY, dataset
    from mapso.ui.marimo import MarimoMap

    US_WATERS = (-128.0, 17.0, -64.0, 50.0)  # lower 48, Gulf of Mexico, Caribbean
    return AIS_DAY, MarimoMap, US_WATERS, dataset, mo


@app.cell
def _(AIS_DAY, mo):
    mo.md(f"""
    # Vessel traffic — a day of AIS in US waters

    Every AIS position broadcast in US waters on {AIS_DAY}, from the public
    [Marine Cadastre](https://coast.noaa.gov/htdata/CMSP/AISDataHandler/) archive
    (NOAA / BOEM): **8.8 million positions from ~20,000 vessels**, joined into tracks and
    cut into hourly pieces (**344k lines**, 9M vertices). The first run downloads that day
    (~340 MB zip) to `data/large/` and builds the tracks.

    - **Brush the time histogram** to see where vessels were in a window (the morning
      ferries, a night at anchor), and pick vessel types in the list. Both filters are
      exact at every zoom: they are dimensions of the tile aggregation.
    - **Click a track** to identify the vessel, or **draw a polygon** (a port entrance, a
      strait) to list the vessels that crossed it.
    """)
    return


@app.cell
def _(MarimoMap, US_WATERS, dataset):
    tracks = MarimoMap(height=560, bounds=US_WATERS)
    tracks.add_data(
        "tracks",
        dataset("ais_tracks"),
        selected_by=["bounds", "polygon", "click"],
        override_big_data_warning=True,  # 8.8M track vertices; tiles send only the view
        persist_parquet_files=True,
    )
    tracks.add_line_layer("tracks", colormap="Bold", color_by="vessel_group", width=1, opacity=0.7,
                          tooltip=["vessel_name", "vessel_group", "distance_km", "mean_speed_knots"])
    tracks.add_filter("tracks", "time", filter_type="range")
    tracks.add_filter("tracks", "vessel_group", filter_type="multiselect")
    tracks_filters_changed = tracks.filters_changed
    return tracks, tracks_filters_changed


@app.cell
def _(mo, tracks):
    _controls = tracks.controls()
    mo.hstack([
        mo.vstack([_controls[("tracks", "vessel_group")], _controls[("tracks", "time")]]),
        tracks,
    ], widths=[1, 2])
    return


@app.cell
def _(mo, tracks):
    # the map's view as (west, south, east, north), following every pan and zoom: an
    # entry in docs/gallery.toml takes it as `bounds` to picture this example in the docs
    mo.md(f"View bounds: `{tracks.view_bounds}`")
    return


@app.cell
def _(mo, tracks, tracks_filters_changed):
    # vessels in view by type - exact, under the filters (so km sailed in the brushed
    # hours); re-runs on pan/zoom/filter
    tracks_filters_changed()
    _by_group = (
        tracks.get_data_in_bounds("tracks", full_resolution=True)
        .aggregate(
            "vessel_group, count(DISTINCT mmsi) AS vessels, round(sum(distance_km)) AS km_sailed",
            "vessel_group",
        )
        .order("vessels DESC")
        .pl()
    )
    mo.vstack([mo.md(f"**{_by_group['vessels'].sum():,} vessels** in view"), _by_group])
    return


@app.cell
def _(mo, tracks):
    # click a track: the vessel(s) under the cursor, nearest first
    _clicked = tracks.get_clicked_data("tracks").project(
        "vessel_name, mmsi, vessel_group, length_m, start_time, end_time, "
        "n_positions, distance_km, mean_speed_knots, max_speed_knots"
    ).limit(5).pl()
    _clicked if len(_clicked) else mo.md("_Click a track to identify the vessel._")
    return


@app.cell
def _(mo, tracks):
    # draw a polygon (a port entrance, a strait): every vessel whose track crosses it
    _passing = (
        tracks.get_data_in_polygons("tracks")
        .aggregate(
            "vessel_name, mmsi, any_value(vessel_group) AS vessel_group, "
            "min(start_time) AS first_seen, max(end_time) AS last_seen",
            "vessel_name, mmsi",
        )
        .order("first_seen")
        .pl()
    )
    mo.vstack([
        mo.md(f"**{len(_passing):,} vessels crossed the drawn polygon(s)**" if len(tracks.drawn_polygons)
              else "_Draw a polygon to list the vessels that crossed it._"),
        _passing,
    ])
    return


@app.cell
def _(tracks):
    # render debug
    tracks.debug_summary()
    return


if __name__ == "__main__":
    app.run()
