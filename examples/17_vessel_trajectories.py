# /// script
# requires-python = ">=3.10,<3.15"
#
# [tool.marimo-studio]
# default = "dashboard"
# ///

import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium", app_title="Vessel trajectories")


@app.cell
async def imports():
    import os
    import sys
    from datetime import timedelta

    import marimo as mo

    # True in the browser (WebAssembly, on the docs site), False in a local kernel
    WASM = sys.platform == "emscripten"
    # where the docs site serves this notebook's files (the export fills it in)
    PUBLIC_URL = None
    public = PUBLIC_URL or str(mo.notebook_location() / "public")

    if WASM:
        # install mapso's wheel from the site (outside it: `await micropip.install("mapso")`)
        import micropip

        await micropip.install(f"{public}/mapso-0.1.0-py3-none-any.whl")

    from mapso.marimo import Map, synced_range

    # The data is read over HTTP from a public git repository, with range requests, so
    # nothing is downloaded whole (set MAPSO_AIS_DATA to try a local build).
    DATA_URL = os.environ.get(
        "MAPSO_AIS_DATA",
        "https://raw.githubusercontent.com/abrichardson00/mapso-example-data/main/ais",
    )
    US_WATERS = (-128.0, 17.0, -64.0, 50.0)
    TEAL, PICKED = "#14a89c", "#d0306e"  # every vessel's 2 hours; the clicked vessel's 5 days
    return DATA_URL, Map, PICKED, TEAL, US_WATERS, mo, synced_range, timedelta


@app.cell(hide_code=True)
def intro(mo):
    mo.md("""
    # Click a vessel, follow its five days

    Every vessel that moved in US waters in the last 2 hours of 1 to 5 June 2023 - about
    12,000 trajectories, each fading out back in time, so you can see which way it is heading
    (AIS from NOAA / BOEM Marine Cadastre). **Click** a trajectory to expand it to its full
    five days, with a dot and a label at its latest position. Click open water to clear.

    Above the map: **pick vessel types** to show and click only those, **drag a range on
    the histogram** to limit the expanded trajectory to a time window (it shows vessels
    broadcasting per hour, or, once you have clicked one, the kilometres it sailed each
    hour), and **restyle** any layer. Below it: the clicked vessel.

    The 2 hours of trajectories are a pre-built tile set: a zoom pyramid, so the whole fleet
    draws at any zoom. The five days are parquet files sorted by vessel, so a click fetches
    only the row group holding that vessel's trajectory. All of it is read from a git
    repository over HTTP. The expanded trajectory and its label are *dynamic* layers: Python
    sets their data on each click.
    """)
    return


@app.cell
def build_map(DATA_URL, Map, PICKED, TEAL, US_WATERS):
    # (no polygon draw tool: vessels are picked by clicking)
    m = Map(height=600, bounds=US_WATERS, draw=False)

    # every vessel's last 2 hours, in 5-minute pieces: a pre-built tile set
    m.add_tiles("recent", f"{DATA_URL}/recent", selected_by="click")
    # each trajectory fades and thins back in time, so its bright end is where the vessel is now
    m.add_line_layer("recent", color=TEAL, width=1.6, width_by="minutes", opacity=0.8,
                     opacity_by="minutes", tooltip=["label", "mean_speed_knots"],
                     name="last 2 hours")
    # vessel type: exact at every zoom, and a click picks only vessels of the types ticked
    m.add_filter("recent", "vessel_group", filter_type="multiselect", label="Vessel type")

    # the clicked vessel's trajectory and latest position, empty until a click. The handles
    # let other cells set their data without naming `m`, so they don't re-run on every pan
    trajectory = m.add_dynamic_data("trajectory")
    # solid, since a fade over five days would be barely visible
    m.add_line_layer("trajectory", color=PICKED, width=3, opacity=0.9,
                     tooltip=["label", "start_time", "mean_speed_knots"], name="trajectory")
    position = m.add_dynamic_data("position")
    m.add_circle_layer("position", color=PICKED, size=6, opacity=1, tooltip=False,
                       name="latest position")
    m.add_text_layer("position", text_by="label", color="#ffffff", size=13, opacity=1,
                     offset=(0, 1.1), halo="rgba(0, 0, 0, 0.85)", tooltip=False,
                     name="label")

    # the controls, each shown by a cell of its own below
    vessel_types = m.controls()[("recent", "vessel_group")]
    layer_control = m.layer_control()

    # the last click: cells reading it re-run on clicks, not pans
    clicked = m.selection_state("recent", "click")

    # The rest of the data, as views the SQL below can name:
    # - trajectories: every vessel's five days in hourly pieces, sorted by vessel (mmsi)
    # - vessels: one row per vessel (name, type, speed, last position, ...)
    # - activity: how many vessels were broadcasting in each hour
    con = m.duckdb_con
    m.read_parquet([f"{DATA_URL}/trajectories/trajectories_{k}.parquet"
                    for k in range(5)]).create_view("trajectories")
    m.read_parquet(f"{DATA_URL}/vessels.parquet").create_view("vessels")
    m.read_parquet(f"{DATA_URL}/activity.parquet").create_view("activity")
    return clicked, con, layer_control, m, position, trajectory, vessel_types


@app.cell
def type_filter(vessel_types):
    vessel_types
    return


@app.cell
def time_window(con, synced_range, timedelta):
    # a time window over the five days, snapping to whole hours; the bars change with
    # the clicked vessel (set_bars)
    activity = con.sql("""
        SELECT TIMESTAMP '2023-06-01' + hours * INTERVAL 1 HOUR AS hour, vessels
        FROM activity ORDER BY hours
    """).fetchall()
    hours = [row[0] for row in activity]
    vessels_per_hour = [row[1] for row in activity]
    ALL_VESSELS = "Vessels broadcasting per hour (UTC)"
    window = synced_range(hours, vessels_per_hour, width=timedelta(hours=1),
                          label=ALL_VESSELS, height=80, snap=True)
    # so the cell setting the bars needn't name `window` (it would re-run on every brush)
    set_bars = window.set_bars
    window
    return ALL_VESSELS, set_bars, vessels_per_hour, window


@app.cell
def layer_style(layer_control):
    layer_control
    return


@app.cell
def map_view(m):
    m
    return


@app.cell
def _(m, mo):
    # the map's view as (west, south, east, north), for docs/gallery.toml
    mo.md(f"View bounds: `{m.view_bounds}`")
    return


@app.cell
def clicked_vessel(ALL_VESSELS, clicked, con, set_bars, vessels_per_hour):
    # Re-runs on each click. Pieces near the click come nearest first; open water finds none.
    clicked().data.create_view("near_click")
    nearest = con.sql("SELECT mmsi FROM near_click LIMIT 1").fetchone()
    vessel = None
    if nearest is None:
        set_bars(vessels_per_hour, label=ALL_VESSELS)
    else:
        mmsi = nearest[0]
        # the vessel's row, as a dict of column -> value
        vessel_row = con.sql(f"SELECT * FROM vessels WHERE mmsi = {mmsi}")
        vessel = dict(zip(vessel_row.columns, vessel_row.fetchone()))
        # copy its five days into a table, so the time window filters them without refetching
        con.execute(f"""
            CREATE OR REPLACE TABLE vessel_trajectory AS
            SELECT * FROM trajectories WHERE mmsi = {mmsi}
        """)
        # the histogram switches to the kilometres it sailed each hour
        km_per_hour = con.sql("""
            SELECT a.hours, coalesce(sum(t.distance_km), 0) AS km
            FROM activity a LEFT JOIN vessel_trajectory t USING (hours)
            GROUP BY a.hours ORDER BY a.hours
        """).fetchall()
        set_bars([row[1] for row in km_per_hour], label=f"km sailed per hour by {vessel['name']}")
    return (vessel,)


@app.cell
def draw_vessel(con, position, trajectory, vessel, window):
    # Re-runs on a click or a new time window: draw the vessel's trajectory in the window,
    # and a dot and label where it ends
    t0, t1 = window.value
    if vessel is None:
        trajectory.clear()
        position.clear()
    else:
        con.execute(f"""
            CREATE OR REPLACE VIEW in_window AS
            SELECT * FROM vessel_trajectory
            WHERE end_time > '{t0}' AND start_time < '{t1}'
        """)
        trajectory.set_data("SELECT * FROM in_window")
        # where the trajectory in the window ends, else the vessel's last position
        position.set_data(f"""
            WITH last_piece AS (
                SELECT end_lon, end_lat FROM in_window ORDER BY end_time DESC LIMIT 1
            )
            SELECT v.label,
                   coalesce(p.end_lon, v.longitude) AS longitude,
                   coalesce(p.end_lat, v.latitude) AS latitude
            FROM vessels v LEFT JOIN last_piece p ON true
            WHERE v.mmsi = {vessel['mmsi']}
        """)
    return t0, t1


@app.cell(hide_code=True)
def vessel_card(mo, t0, t1, vessel):
    # the clicked vessel as plain values, for the dashboard view (it reads them as JSON)
    vessel_overview = {
        "window": [t0.isoformat(), t1.isoformat()],
        "vessel": None if vessel is None else {
            "name": vessel["name"],
            "type": vessel["vessel_group"],
            "mmsi": vessel["mmsi"],
            "imo": vessel["imo"],
            "status": vessel["nav_status"],
            "last_seen": vessel["last_seen"].isoformat(),
            "speed_knots": vessel["speed_knots"],
            "km_sailed": vessel["km_sailed"],
            "length_m": vessel["length_m"],
        },
    }

    def _fmt(value, unit="", digits=1):
        return "-" if value is None else f"{value:,.{digits}f}{unit}"

    _when = f"Trajectory from {t0:%a %d %b %H:%M} to {t1:%a %d %b %H:%M} UTC."
    if vessel is None:
        _card = mo.md(f"_Click a vessel._ {_when}")
    else:
        _card = mo.vstack([
            mo.md(f"### {vessel['name']}\n"
                  f"{vessel['vessel_group']} · MMSI {vessel['mmsi']}"
                  + (f" · {vessel['imo']}" if vessel["imo"] else "")
                  + f" · last seen {vessel['last_seen']:%a %d %b %H:%M} UTC, "
                  f"{vessel['nav_status']}. " + _when),
            mo.hstack([
                mo.stat(_fmt(vessel["speed_knots"], " kn"), label="speed"),
                mo.stat(_fmt(vessel["km_sailed"], " km", 0), label="sailed in 5 days"),
                mo.stat(_fmt(vessel["length_m"], " m", 0), label="length"),
            ], justify="start"),
        ])
    _card
    return (vessel_overview,)


if __name__ == "__main__":
    app.run()
