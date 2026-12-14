# /// script
# requires-python = ">=3.10,<3.15"
# ///

import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium", app_title="Vessel trajectories")


@app.cell
async def imports():
    import os
    import sys
    from datetime import datetime, timedelta

    import marimo as mo

    # True in the browser (WebAssembly, on the docs site), False in a local kernel
    WASM = sys.platform == "emscripten"
    # where the docs site serves this notebook's files (the export fills it in)
    PUBLIC_URL = None
    public = PUBLIC_URL or str(mo.notebook_location() / "public")

    if WASM:
        # mapso isn't on PyPI yet: install its wheel from the site. Its dependencies
        # resolve as with pip: Pyodide's builds of the compiled ones, PyPI for the rest.
        import micropip

        await micropip.install(f"{public}/mapso-0.1.0-py3-none-any.whl")

    from mapso.ui.marimo import MarimoMap, synced_range

    # The data lives in a public git repository and is read from it over HTTP, here and
    # in the browser alike: range requests, so nothing is downloaded whole. Built by
    # ais/build.py in that repository (set MAPSO_AIS_DATA to try a local build).
    DATA_URL = os.environ.get(
        "MAPSO_AIS_DATA",
        "https://raw.githubusercontent.com/abrichardson00/mapso-example-data/main/ais",
    )
    START = datetime(2023, 6, 1)  # the data covers five days from here (UTC)
    HOURS = 24 * 5
    MAX_VESSELS = 15  # the most trajectories a polygon draws
    US_WATERS = (-128.0, 17.0, -64.0, 50.0)
    TEAL, PICKED = "#14a89c", "#d0306e"  # every vessel's 2 hours; the selection's trajectories
    return (DATA_URL, HOURS, MAX_VESSELS, MarimoMap, PICKED, START, TEAL, US_WATERS, mo,
            synced_range, timedelta)


@app.cell(hide_code=True)
def intro(mo):
    mo.md("""
    # Click a vessel, follow its week

    Every vessel that moved in US waters in the last 2 hours of 1 to 5 June 2023 - about
    12,000 trajectories, each fading out back in time, so you can see which way it is heading
    (AIS from NOAA / BOEM Marine Cadastre). **Click** a trajectory, or **draw a polygon**
    across some (the fifteen that sailed furthest in those 2 hours are drawn), to expand
    it to its full five days, with a dot and a label at its latest position. Click open
    water to clear.

    **Brush the histogram** to limit the expanded trajectories to a time window: it shows
    vessels broadcasting per hour, or, once you have selected some, the kilometres they
    sailed each hour. **Restyle** a layer in the panel beside the map.

    The 2 hours of trajectories are a pre-built tile set: a zoom pyramid, so the whole fleet
    draws at any zoom. The five days are parquet files sorted by vessel, so a selection
    fetches only the few kilobytes holding those vessels' trajectories. All of it is read from a
    git repository over HTTP. The expanded trajectories and labels are *dynamic* layers: Python
    sets their data on each selection.
    """)
    return


@app.cell
def build_map(DATA_URL, MarimoMap, PICKED, TEAL, US_WATERS):
    m = MarimoMap(height=600, bounds=US_WATERS)

    # every vessel's last 2 hours, in 5-minute pieces: a tile set (no build here, and no
    # spatial extension needed), drawn from a zoom pyramid zoomed out and from full
    # resolution zoomed in
    m.add_tiles("recent", f"{DATA_URL}/recent", selected_by=["click", "polygon"])
    # each trajectory fades out (and thins) back in time by its age, so it is faint but for
    # its last hours, and its bright end is where the vessel is now
    m.add_line_layer("recent", color=TEAL, width=1.6, width_by="minutes", opacity=0.8,
                     opacity_by="minutes", tooltip=["label", "mean_speed_knots"],
                     name="last 2 hours")

    # the selected vessels' trajectories and labels: dynamic sources, empty until a selection
    m.add_dynamic_data("trajectory")
    # solid: faded like the 2 hours, most of five days would be barely visible
    m.add_line_layer("trajectory", color=PICKED, width=3, opacity=0.9,
                     tooltip=["label", "start_time", "mean_speed_knots"], name="trajectories")
    m.add_dynamic_data("picked")
    m.add_circle_layer("picked", color=PICKED, size=6, opacity=1, tooltip=False,
                       name="latest positions")
    m.add_text_layer("picked", text_by="label", color="#ffffff", size=13, opacity=1,
                     offset=(0, 1.1), halo="rgba(0, 0, 0, 0.85)", tooltip=False,
                     name="labels")

    # every vessel's trajectory pieces in five files of consecutive mmsi ranges, sorted by
    # mmsi (a web server can't list a folder, so the files are named): a vessel's five
    # days sit together, so a filter on mmsi reads one small row group per vessel
    trajectories = m.read_parquet(
        [f"{DATA_URL}/trajectories/trajectories_{k}.parquet" for k in range(5)])
    # one row per vessel (name, type, speed, ...), sorted by mmsi: a selection's few
    # vessels cost a row group each
    vessel_info = m.read_parquet(f"{DATA_URL}/vessels.parquet")
    # vessels broadcasting per hour (120 rows): the time slider's bars
    activity = m.read_parquet(f"{DATA_URL}/activity.parquet").order("hours").pl()
    state = {"click": None, "polygons": (), "mode": None, "drawn": None,
             "fetched": None, "vessels": None, "n_selected": 0}
    return activity, m, state, trajectories, vessel_info


@app.cell
def time_window(START, activity, synced_range, timedelta):
    # a brushable histogram over the five days; its brush lives in the kernel, so every
    # view of the notebook shows the same window. The bars change with the selection.
    ALL_VESSELS = "Vessels broadcasting per hour (UTC) · brush to limit the trajectories"
    window = synced_range([START + timedelta(hours=h) for h in activity["hours"]],
                          activity["vessels"], width=timedelta(hours=1),
                          label=ALL_VESSELS, height=80)
    window
    return ALL_VESSELS, window


@app.cell
def hours_window(START, timedelta, window):
    # the brush, snapped out to whole hours (the trajectories are hourly pieces) - in the
    # control too, so every view's brush shows the window the trajectories are drawn for
    def _hour(t, up):
        h = (t - START) / timedelta(hours=1)
        return START + timedelta(hours=int(-(-h // 1) if up else h // 1))

    t0, t1 = _hour(window.value[0], False), _hour(window.value[1], True)
    if window.widget.selection is not None and (t0, t1) != window.value:
        window.value = (t0, t1)
    return t0, t1


@app.cell
def map_view(m, mo):
    mo.hstack([m, m.layer_control()], widths=[3, 1], align="start")
    return


@app.cell
def selection(MAX_VESSELS, m, state, vessel_info):
    # Re-runs on every map interaction (it references m); only a new click or a change to
    # the drawn polygons selects again, and the latest of the two wins
    _click = None if m.new_click is None else tuple(float(v) for v in m.new_click)
    _polygons = tuple(sorted(m.drawn_polygons.items()))
    _changed = True
    if _polygons != state["polygons"]:
        if _polygons:
            state["mode"] = "polygon"
        elif state["mode"] == "polygon":  # the last polygon was deleted
            state["mode"] = None
    elif _click != state["click"]:
        state["mode"] = "click" if _click is not None else state["mode"]
    else:
        _changed = False
    state["click"], state["polygons"] = _click, _polygons

    if _changed:
        # the selected vessels, ranked: the trajectory nearest a click, or the trajectories
        # crossing the polygons by distance sailed in the 2 hours
        if state["mode"] == "click":
            _ranked = m.get_clicked_data("recent").limit(1).project("mmsi, 0.0 AS km")
        elif state["mode"] == "polygon":
            _ranked = m.get_data_in_polygons("recent").aggregate(
                "mmsi, sum(distance_km) AS km", "mmsi")
        else:
            _ranked = None
        if _ranked is None:
            state["n_selected"], state["vessels"] = 0, None
        else:
            _top = _ranked.order("km DESC").limit(MAX_VESSELS).fetchall()
            state["n_selected"] = (len(_top) if state["mode"] == "click"
                                   else _ranked.aggregate("count(*)").fetchone()[0])
            # their details, in rank order (the filter on mmsi reads a row group each)
            _ids = ", ".join(str(int(mmsi)) for mmsi, _ in _top) or "NULL"
            _rank = ", ".join(f"({int(mmsi)}, {i})" for i, (mmsi, _) in enumerate(_top))
            state["vessels"] = None if not _top else m.duckdb_con.sql(f"""
                SELECT v.* FROM ({vessel_info.filter(f"mmsi IN ({_ids})").sql_query()}) v
                JOIN (VALUES {_rank}) r(mmsi, rank) USING (mmsi) ORDER BY r.rank
            """).pl()
    vessels, n_selected = state["vessels"], state["n_selected"]
    return n_selected, vessels


@app.cell
def draw_trajectories(ALL_VESSELS, HOURS, activity, m, state, t0, t1, trajectories, vessels,
                      window):
    # Fill the dynamic layers for the selection and the time window, when either changed
    # (this cell references m too, so it also re-runs on every map move)
    _mmsis = None if vessels is None or vessels.is_empty() else tuple(vessels["mmsi"])
    if _mmsis != state["fetched"]:
        # a new selection: fetch its five days of trajectories once (a few row groups over
        # HTTP) into a table, which the time window then filters without refetching,
        # and show when those vessels were sailing under the brush
        state["fetched"] = _mmsis
        if _mmsis is None:
            window.set_bars(activity["vessels"], label=ALL_VESSELS)
        else:
            _ids = ", ".join(str(int(x)) for x in _mmsis)
            m.duckdb_con.execute("CREATE OR REPLACE TEMP TABLE selected_trajectories AS "
                                 + trajectories.filter(f"mmsi IN ({_ids})").sql_query())
            _km = dict(m.duckdb_con.sql("SELECT hours, sum(distance_km) "
                                        "FROM selected_trajectories GROUP BY hours").fetchall())
            _who = "the selected vessel" if len(_mmsis) == 1 else f"the {len(_mmsis)} vessels"
            window.set_bars([_km.get(h, 0) for h in range(HOURS)],
                            label=f"km sailed per hour by {_who} · brush to limit the "
                                  "trajectories")
    _key = (_mmsis, t0, t1)
    if _key != state["drawn"]:
        state["drawn"] = _key
        if _mmsis is None:
            m.set_data("trajectory", trajectories.limit(0))
            m.set_data("picked", "SELECT 0 AS mmsi, '' AS label, 0.0 AS longitude, "
                                 "0.0 AS latitude LIMIT 0")
        else:
            _in_window = m.duckdb_con.sql(
                "FROM selected_trajectories "
                f"WHERE end_time > TIMESTAMP '{t0}' AND start_time < TIMESTAMP '{t1}'")
            m.set_data("trajectory", _in_window)
            # each label at the end of its vessel's trajectory in the window (with none there
            # - a vessel moored throughout - at its last position)
            _rows = ", ".join(
                "({}, '{}', {}, {})".format(int(v["mmsi"]), v["label"].replace("'", "''"),
                                           v["longitude"], v["latitude"])
                for v in vessels.iter_rows(named=True))
            _ends = _in_window.aggregate(
                "mmsi, arg_max(end_lon, end_time) AS lon, arg_max(end_lat, end_time) AS lat",
                "mmsi")
            m.set_data("picked", f"""
                SELECT v.mmsi, v.label,
                       coalesce(e.lon, v.longitude) AS longitude,
                       coalesce(e.lat, v.latitude) AS latitude
                FROM (VALUES {_rows}) v(mmsi, label, longitude, latitude)
                LEFT JOIN ({_ends.sql_query()}) e USING (mmsi)
            """)
    return


@app.cell(hide_code=True)
def vessel_card(mo, n_selected, t0, t1, vessels):
    def _fmt(value, unit="", digits=1):
        return "-" if value is None else f"{value:,.{digits}f}{unit}"

    _when = f"Trajectories from {t0:%a %d %b %H:%M} to {t1:%a %d %b %H:%M} UTC."
    if vessels is None or vessels.is_empty():
        _card = mo.md(f"_Click a vessel, or draw a polygon around some._ {_when}")
    elif vessels.height == 1:
        _v = vessels.row(0, named=True)
        _card = mo.vstack([
            mo.md(f"### {_v['name']}\n"
                  f"{_v['vessel_group']} · MMSI {_v['mmsi']}"
                  + (f" · {_v['imo']}" if _v["imo"] else "")
                  + f" · last seen {_v['last_seen']:%a %d %b %H:%M} UTC, {_v['nav_status']}. "
                  + _when),
            mo.hstack([
                mo.stat(_fmt(_v["speed_knots"], " kn"), label="speed"),
                mo.stat(_fmt(_v["km_sailed"], " km", 0), label="sailed in 5 days"),
                mo.stat(_fmt(_v["length_m"], " m", 0), label="length"),
            ], justify="start"),
        ])
    else:
        _of = (f": the {vessels.height} that sailed furthest in the last 2 hours, "
               f"of {n_selected:,} in the polygon"
               if n_selected > vessels.height else "")
        _rows = "\n".join(
            f"| {v['name']} | {v['vessel_group']} | {_fmt(v['speed_knots'], ' kn')} "
            f"| {_fmt(v['km_sailed'], ' km', 0)} | {v['last_seen']:%a %d %b %H:%M} |"
            for v in vessels.iter_rows(named=True))
        _card = mo.md(f"### {vessels.height} vessels{_of}\n{_when}\n\n"
                      "| vessel | type | speed | sailed in 5 days | last seen (UTC) |\n"
                      "|---|---|---|---|---|\n" + _rows)
    _card
    return


if __name__ == "__main__":
    app.run()
