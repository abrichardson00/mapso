import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo

    from example_data import AIS_DAY, dataset
    from mapso.ui.marimo import MarimoMap

    US_WATERS = (-128.0, 17.0, -64.0, 50.0)
    return AIS_DAY, MarimoMap, US_WATERS, dataset, mo


@app.cell
def _(AIS_DAY, mo):
    mo.md(f"""
    # Click a vessel, follow its day: dynamic layers

    The tracks are a built source: 344k hourly AIS tracks of ~20,000 vessels in US waters
    on {AIS_DAY}, served as vector tiles. The two layers on top are **dynamic**: plain
    Python sets their data on every click.

    - **Click a track.** The vessel's every position that day appears, coloured by speed.
    - The **encounters** layer shows each other vessel that came within ~1 km of it
      within 3 minutes: a spatio-temporal join over 8.8M positions in DuckDB, run on the
      click (well under a second).
    - **Draw a polygon** around part of the vessel's path to list the positions inside it.
    """)
    return


@app.cell
def _(MarimoMap, US_WATERS, dataset):
    POSITIONS = f"read_parquet('{dataset('ais')}')"

    m = MarimoMap(height=560, bounds=US_WATERS)
    m.add_data("tracks", dataset("ais_tracks"), selected_by="click",
               override_big_data_warning=True, persist_parquet_files=True)
    m.add_line_layer("tracks", color="#5b6b7a", width=1, opacity=0.5,
                     tooltip=["vessel_name", "vessel_group"])

    # dynamic sources start empty: set_data() fills them on each click
    m.add_dynamic_data("vessel", selected_by="polygon")
    m.add_circle_layer("vessel", colormap="Hokusai1", color_by="speed_knots", size=1.2,
                       opacity=0.9, tooltip=["time", "speed_knots", "nav_status"])
    m.add_dynamic_data("encounters", selected_by="bounds")
    m.add_circle_layer("encounters", colormap="Bold", color_by="vessel_group", size=3,
                       opacity=0.9, tooltip=["vessel_name", "vessel_group", "closest_at"])

    selected = {"mmsi": None}  # the vessel the dynamic layers currently show
    return POSITIONS, m, selected


@app.cell
def _(m):
    m
    return


@app.cell
def _(POSITIONS, m, mo, selected):
    # Re-runs on every map interaction (it references m). Only a click on a DIFFERENT
    # vessel does any work: the two queries, and set_data on the dynamic layers.
    _hit = m.get_clicked_data("tracks").project("mmsi, vessel_name, vessel_group").limit(1).pl() \
        if m.new_click is not None else None
    if _hit is not None and len(_hit) and _hit["mmsi"][0] != selected["mmsi"]:
        _mmsi = int(_hit["mmsi"][0])
        selected["mmsi"] = _mmsi
        selected["name"] = _hit["vessel_name"][0]
        m.set_data("vessel", f"""
            SELECT mmsi, time, latitude, longitude, speed_knots, course, nav_status
            FROM {POSITIONS} WHERE mmsi = {_mmsi} ORDER BY time
        """)
        # other vessels within ~1 km (0.01 deg lat) and 3 minutes of any of its positions:
        # a range join DuckDB runs on the 8.8M positions directly from parquet
        m.set_data("encounters", f"""
            SELECT p.mmsi, any_value(p.vessel_name) AS vessel_name,
                   any_value(p.vessel_group) AS vessel_group,
                   arg_min(p.time, abs(p.latitude - v.latitude) + abs(p.longitude - v.longitude)) AS closest_at,
                   arg_min(p.latitude, abs(p.latitude - v.latitude) + abs(p.longitude - v.longitude)) AS latitude,
                   arg_min(p.longitude, abs(p.latitude - v.latitude) + abs(p.longitude - v.longitude)) AS longitude,
                   count(*) AS n_close_positions
            FROM {POSITIONS} p
            JOIN (SELECT time, latitude, longitude FROM {POSITIONS} WHERE mmsi = {_mmsi}) v
              ON p.time BETWEEN v.time - INTERVAL 3 MINUTE AND v.time + INTERVAL 3 MINUTE
             AND abs(p.latitude - v.latitude) < 0.01
             AND abs(p.longitude - v.longitude) < 0.01 / cos(radians(v.latitude))
            WHERE p.mmsi <> {_mmsi}
            GROUP BY p.mmsi
        """)
    mo.md(f"Showing **{selected['name']}** (MMSI {selected['mmsi']})" if selected["mmsi"]
          else "_Click a track to follow that vessel._")
    return


@app.cell
def _(m, mo, selected):
    # the encounters in view: a selection on a dynamic source, like on any other
    _enc = (m.get_data_in_bounds("encounters").project(
        "vessel_name, vessel_group, closest_at, n_close_positions").order("closest_at").pl()
        if selected["mmsi"] else None)
    mo.vstack([mo.md(f"**{len(_enc)} encounters in view**"), _enc]) if _enc is not None else None
    return


@app.cell
def _(m, mo, selected):
    # positions of the vessel inside the drawn polygon(s)
    _inside = (m.get_data_in_polygons("vessel").project("time, speed_knots, nav_status")
               .order("time").pl()
               if selected["mmsi"] and m.drawn_polygons else None)
    (mo.vstack([mo.md(f"**{len(_inside)} positions** inside the polygon(s), "
                      f"{_inside['time'].min()} to {_inside['time'].max()}"), _inside])
     if _inside is not None and len(_inside) else mo.md("_Draw a polygon over the vessel's path._"))
    return


if __name__ == "__main__":
    app.run()
