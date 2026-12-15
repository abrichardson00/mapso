"""Synced filter controls: the map's filter is the state, a view's write moves the filter
and is re-broadcast to every view, a view that mounts later sees the current state, and
the bins follow the map (crossfilter)."""

from datetime import date, datetime

import pytest

from mapso import synthetic
from mapso.map import Map
from mapso.map.controls import from_wire, to_wire
from mapso.widget.controls import CategoryControl, RangeControl, SelectControl
from testutil import AGG_POLICY

WORLD = {"_sw": {"lng": -180, "lat": -85}, "_ne": {"lng": 180, "lat": 85}}
EUROPE = {"_sw": {"lng": 0, "lat": 45}, "_ne": {"lng": 10, "lat": 55}}


def _capture(widget):
    """Every message the widget sends to the front end (`send_state` goes through _send)."""
    sent = []
    widget._send = lambda msg, buffers=None: sent.append(msg)
    return sent


def _view_writes(widget, **state):
    """What marimo does with a view's write: `widget.set_state(state)` (under ipywidgets'
    property lock, which is what normally suppresses the echo)."""
    widget.set_state(state)


@pytest.fixture
def m():
    df = synthetic.timestamped_points(n=3000, span_hours=24 * 365, bbox=(-10, 35, 30, 65))
    m = Map()
    m.add_data("ev", df, selected_by=["bounds"], simplification=AGG_POLICY)
    m.add_layer("ev", "circle")
    m.add_filter("ev", "ts")
    m.add_filter("ev", "category", filter_type="multiselect")
    m.show()
    return m


def test_controls_start_as_noops_from_the_scanned_histogram(m):
    controls = m.controls()
    assert set(controls) == {("ev", "ts"), ("ev", "category")}
    t, c = controls[("ev", "ts")], controls[("ev", "category")]
    assert isinstance(t, RangeControl) and isinstance(c, CategoryControl)

    col = m.sources["ev"].columns["ts"]
    assert t.kind == "time" and t.domain == [to_wire(col["min"], True), to_wire(col["max"], True)]
    assert len(t.bins["x"]) == len(col["histogram"]) and t.bins["width"] > 0
    assert t.selection is None  # no brush = keeps every row
    assert c.options[0]["value"] == "alpha" and sorted(c.selected) == sorted(c.options[i]["value"] for i in range(4))
    # merely displaying a control must not count as filtering (no raw full-res fallback)
    assert all(f.is_noop() for f in m.filters["ev"].values())
    assert m._source_filter_signature("ev") == ()


def test_view_write_moves_the_filter_and_is_rebroadcast(m):
    t = m.controls()[("ev", "ts")]
    sent = _capture(t)
    lo, hi = t.domain
    mid = lo + (hi - lo) / 2
    _view_writes(t, selection=[lo, mid])

    f = m.filters["ev"]["ev_ts_range"]
    assert f.range_lower == m.sources["ev"].columns["ts"]["min"]  # snapped to the exact min
    assert f.range_upper == from_wire(mid, f.range_lower) and isinstance(f.range_upper, datetime)
    assert not f.is_noop()
    # ipywidgets' echo (dropped by marimo) AND our explicit update for every other view
    assert [msg["method"] for msg in sent] == ["echo_update", "update"]
    assert sent[-1]["state"] == {"selection": [lo, mid]}
    # the map re-rendered under the filter: the bounds selection honours it
    rows = m.get_data_in_bounds("ev", full_resolution=True).pl()
    assert 0 < len(rows) < 3000 and rows["ts"].max() <= f.range_upper


def test_clearing_or_brushing_the_whole_domain_is_a_noop(m):
    t = m.controls()[("ev", "ts")]
    f = m.filters["ev"]["ev_ts_range"]
    lo, hi = t.domain
    _view_writes(t, selection=[lo + 1e9, hi - 1e9])
    assert not f.is_noop()
    _view_writes(t, selection=None)
    assert f.is_noop() and f.range_lower == m.sources["ev"].columns["ts"]["min"]
    _view_writes(t, selection=[lo, hi])
    assert f.is_noop()


def test_repeating_the_same_write_does_not_rerender(m, monkeypatch):
    t = m.controls()[("ev", "ts")]
    calls = []
    monkeypatch.setattr(m, "_rerender_source", lambda name: calls.append(name))
    lo, hi = t.domain
    _view_writes(t, selection=[lo, lo + (hi - lo) / 3])
    assert calls == ["ev"]
    _view_writes(t, selection=[lo, lo + (hi - lo) / 3])  # the echo from another view
    assert calls == ["ev"]


def test_a_date_column_gets_dates_back():
    df = synthetic.dated_points(n=1500, n_days=400)
    m = Map()
    m.add_data("d", df, simplification=AGG_POLICY)
    m.add_layer("d", "circle")
    m.add_filter("d", "date")
    m.show()
    t = m.controls()[("d", "date")]
    lo, hi = t.domain
    _view_writes(t, selection=[lo + 10 * 86400e3, lo + 20 * 86400e3])
    f = m.filters["d"]["d_date_range"]
    assert isinstance(f.range_lower, date) and not isinstance(f.range_lower, datetime)
    assert (f.range_upper - f.range_lower).days == 10 and not f.is_noop()
    _view_writes(t, selection=None)
    assert f.is_noop()


def test_a_numeric_column_with_nulls_gets_a_range_control():
    # a NULL used to be binned as a NULL histogram bar, which the control can't place
    import polars as pl

    df = synthetic.uniform_points(n=500).with_columns(
        speed=pl.when(pl.int_range(pl.len()) % 5 == 0).then(None)
        .otherwise(pl.int_range(pl.len()).cast(pl.Float64)))
    m = Map()
    m.add_data("d", df)
    m.add_layer("d", "circle")
    m.add_filter("d", "speed")
    histogram = m.sources["d"].columns["speed"]["histogram"]
    assert histogram["speed"].null_count() == 0
    assert m.controls()[("d", "speed")].domain[1] == 499.0


def test_crossfilter_spreads_a_tile_time_bucket_over_its_bins(m, monkeypatch):
    # on a tile `ts` holds month STARTS; binned on the start alone, each month's count
    # piled into one histogram bin and left the next ~7 empty - a comb under the brush.
    # (A budget of 0 makes the crossfilter read the tile: 3000 rows would be read raw.)
    monkeypatch.setattr("mapso.map.config.CROSSFILTER_FULL_RES_MAX_ROWS", 0)
    assert m.sources["ev"].layout.time_bucket == {"ts": "month"}
    t = m.controls()[("ev", "ts")]
    assert sum(t.current["count"]) == pytest.approx(3000)  # spreading keeps every row
    static = sum(1 for c in t.bins["count"] if c)
    assert sum(1 for c in t.current["count"] if c) >= 0.9 * static
    assert all(min(abs(x - b) for b in t.bins["x"]) < t.bins["width"] for x in t.current["x"])


def test_with_everything_in_view_every_bar_is_full():
    # few enough features in view are counted RAW: a tile's counts are exact in total but
    # not per bin (time buckets spread over bins, a measure's per-group mean), so every
    # bar looked a little short of its total with the whole dataset in view
    df = synthetic.timestamped_points(n=3000, span_hours=24 * 365, bbox=(-10, 35, 30, 65))
    m = Map()
    m.add_data("ev", df, simplification=AGG_POLICY)
    m.add_layer("ev", "circle")
    m.add_filter("ev", "ts")
    m.add_filter("ev", "value", filter_type="range")
    m.show()
    m._handle_update({"type": "change", "name": "view_state", "new": {"zoom": 3, "bounds": WORLD}})
    assert m._crossfilter_read("ev", "x")[3] is False  # not aggregated: the raw rows
    for column in ("ts", "value"):
        c = m.controls()[("ev", column)]
        lo, w = c.domain[0], c.bins["width"]
        current = {round((x - lo) / w): n for x, n in zip(c.current["x"], c.current["count"], strict=True)}
        assert [current.get(round((x - lo) / w), 0) for x in c.bins["x"]] == c.bins["count"], column


def test_a_column_with_few_values_gets_one_bar_per_value():
    # 24 hourly values in 101 even bins drew 24 bars with gaps between: a comb
    import polars as pl

    df = synthetic.timestamped_points(n=2400, span_hours=24).with_columns(
        hour=pl.col("ts").dt.truncate("1h"), score=pl.int_range(pl.len()) % 4 + 1)
    m = Map()
    m.add_data("ev", df)
    m.add_layer("ev", "circle")
    for col, n in (("hour", 24), ("score", 4)):
        info = m.sources["ev"].columns[col]
        assert info["histogram_per_value"] and len(info["histogram"]) <= n
        m.add_filter("ev", col)
        bins = m.controls()[("ev", col)].bins
        assert len(bins["x"]) == len(info["histogram"]) and sum(bins["count"]) == 2400
    assert "histogram_per_value" not in m.sources["ev"].columns["ts"]  # 2400 distinct


def test_timestamp_histogram_bins_ignore_the_session_time_zone():
    # the bins used to go through to_timestamp() (a TIMESTAMPTZ) cast back to TIMESTAMP,
    # which shifted them by the session's UTC offset: the brush's domain (the column's
    # min/max) and its bars then disagreed by hours
    m = Map()
    m.duckdb_con.execute("SET TimeZone = 'Asia/Kolkata'")  # +05:30, no DST
    m.add_data("ev", synthetic.timestamped_points(n=2000, span_hours=24))
    ts = next(c for c, v in m.sources["ev"].columns.items()
              if "TIMESTAMP" in str(v.get("data_type")) and "histogram" in v)
    info = m.sources["ev"].columns[ts]
    bins = info["histogram"][ts]
    assert bins.min() == info["min"] and bins.max() <= info["max"]


def test_category_clicks_filter_and_everything_selected_is_a_noop(m):
    c = m.controls()[("ev", "category")]
    f = m.filters["ev"]["ev_category_multiselect"]
    sent = _capture(c)
    _view_writes(c, selected=["alpha", "gamma"])
    assert f.selected == ["alpha", "gamma"] and not f.is_noop()
    assert sent[-1] == {"method": "update", "state": {"selected": ["alpha", "gamma"]}, "buffer_paths": []}
    rows = m.get_data_in_bounds("ev", full_resolution=True).pl()
    assert set(rows["category"].unique()) == {"alpha", "gamma"}
    _view_writes(c, selected=[o["value"] for o in c.options])
    assert f.is_noop()


def test_controls_are_built_once_and_a_late_view_gets_the_current_state(m):
    first = m.controls()
    t = first[("ev", "ts")]
    lo, hi = t.domain
    _view_writes(t, selection=[lo, lo + (hi - lo) / 4])
    # a re-run returns the same widgets (the brush is kept, nothing is reset)
    again = m.controls()
    assert again[("ev", "ts")] is t and again[("ev", "category")] is first[("ev", "category")]
    assert m._control("ev", "ts") is t and m._control("ev", "ev_ts_range") is t
    # a view mounting now reads the model's state - the brush is a trait, not a message
    state = t.get_state()
    assert state["selection"] == [lo, lo + (hi - lo) / 4] and state["domain"] == [lo, hi]
    assert "bins" in state and "current" in state


def test_a_filter_added_later_gets_a_control(m):
    assert ("ev", "value") not in m.controls()
    m.add_filter("ev", "value")
    assert isinstance(m.controls()[("ev", "value")], RangeControl)


def test_programmatic_filter_change_syncs_the_control(m):
    t = m.controls()[("ev", "ts")]
    sent = _capture(t)
    m._update_filter_property("ev", "ev_ts_range",
                              {"range_lower": datetime(2020, 3, 1), "range_upper": datetime(2020, 4, 1)})
    assert t.selection == [to_wire(datetime(2020, 3, 1), True), to_wire(datetime(2020, 4, 1), True)]
    assert sent[-1]["state"] == {"selection": t.selection}  # pushed to every view
    m._update_filter_property("ev", "ev_ts_range", {
        "range_lower": m.sources["ev"].columns["ts"]["min"], "range_upper": m.sources["ev"].columns["ts"]["max"]})
    assert t.selection is None


def test_crossfilter_counts_follow_the_viewport_and_the_other_filters(m):
    t, c = m.controls()[("ev", "ts")], m.controls()[("ev", "category")]
    assert sum(t.current["count"]) == pytest.approx(3000) and sum(c.current.values()) == pytest.approx(3000)
    assert set(c.current) == {"alpha", "beta", "gamma", "delta"}

    # the category filter narrows the time histogram, but NOT its own bars
    _view_writes(c, selected=["alpha"])
    assert sum(t.current["count"]) == pytest.approx(750)
    assert sum(c.current.values()) == pytest.approx(3000)

    # a viewport narrows both; the time control still excludes only its own filter
    m._handle_update({"type": "change", "name": "view_state", "new": {"zoom": 6, "bounds": EUROPE}})
    in_view = m.get_data_in_bounds("ev", full_resolution=True).pl()  # under the category filter
    assert 0 < len(in_view) < 750
    assert sum(t.current["count"]) == pytest.approx(len(in_view))
    assert c.current["alpha"] == pytest.approx(len(in_view))
    assert sum(c.current.values()) > len(in_view)  # the other categories, in view, unfiltered
    # the time control's bins line up with its static histogram grid
    assert all(min(abs(x - b) for b in t.bins["x"]) < t.bins["width"] for x in t.current["x"])


def test_crossfilter_counts_the_selection_mode_selection():
    # with a selection-mode control, the filter controls count THAT selection - drawn
    # polygons or a click - exactly as get_selection returns it, not the viewport
    df = synthetic.timestamped_points(n=3000, span_hours=24 * 365, bbox=(-10, 35, 30, 65))
    m = Map()
    m.add_data("ev", df, selected_by=["bounds", "polygon", "click"], simplification=AGG_POLICY)
    m.add_layer("ev", "circle")
    m.add_filter("ev", "ts")
    m.add_filter("ev", "category", filter_type="multiselect")
    m.show()
    t, c = m.controls()[("ev", "ts")], m.controls()[("ev", "category")]
    mode = m.selection_mode_control("ev", value="viewport")
    m._handle_update({"type": "change", "name": "view_state", "new": {"zoom": 6, "bounds": EUROPE}})
    in_view = len(m.get_selection("ev", "viewport").pl())
    assert sum(t.current["count"]) == pytest.approx(in_view)

    # polygons mode, nothing drawn yet: an empty selection, so zero counts
    mode.value = "polygons"
    assert sum(t.current["count"]) == 0
    square = {"type": "Polygon", "coordinates": [[[-10, 35], [5, 35], [5, 50], [-10, 50], [-10, 35]]]}
    m._handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": square}]})
    in_polygon = m.get_selection("ev", "polygons").pl()
    assert 0 < len(in_polygon) != in_view
    assert sum(t.current["count"]) == pytest.approx(len(in_polygon))
    # the other filter still narrows it, and a control still ignores its own filter
    _view_writes(c, selected=["alpha"])
    alpha = in_polygon.filter(in_polygon["category"] == "alpha")
    assert sum(t.current["count"]) == pytest.approx(len(alpha))
    assert sum(c.current.values()) == pytest.approx(len(in_polygon))
    # deleting the polygon empties it again; back to the viewport on a mode change
    m._handle_update({"type": "change", "name": "draw_features_deleted",
                     "new": [{"id": "p1", "geometry": square}]})
    assert sum(t.current["count"]) == 0
    mode.value = "viewport"
    assert c.current["alpha"] == pytest.approx(len(m.get_selection("ev", "viewport").pl()))


def test_crossfilter_can_be_switched_off(m):
    m.crossfilter = False
    t = m.controls()[("ev", "ts")]
    assert t.current is None
    m._handle_update({"type": "change", "name": "view_state", "new": {"zoom": 6, "bounds": EUROPE}})
    assert t.current is None


def test_filter_listeners_run_on_any_change(m):
    seen = []
    m.on_filter_change(lambda map_, src, name: seen.append((src, name)))
    t = m.controls()[("ev", "ts")]
    lo, hi = t.domain
    _view_writes(t, selection=[lo, lo + (hi - lo) / 2])
    m._update_filter_property("ev", "ev_category_multiselect", {"selected": ["beta"]})
    assert seen == [("ev", "ev_ts_range"), ("ev", "ev_category_multiselect")]


def test_select_control_holds_and_rebroadcasts_its_value():
    s = SelectControl({"Auto": "auto", "Viewport": "viewport"}, label="Selection")
    assert s.value == "auto" and s.options[1] == {"label": "Viewport", "value": "viewport"}
    sent = _capture(s)
    seen = []
    s.on_change(seen.append)
    _view_writes(s, value="viewport")
    assert seen == ["viewport"] and sent[-1]["state"] == {"value": "viewport"}
    s.set_value("auto", notify=False)  # from Python: synced by traitlets, callbacks skipped
    assert seen == ["viewport"] and sent[-1] == {"method": "update", "state": {"value": "auto"}, "buffer_paths": []}


def test_marimo_wrappers_keep_their_shapes(m):
    from mapso.ui.marimo import SyncedElement, filter_controls, filter_options, synced_select

    controls, changed = filter_controls(m)
    assert set(controls) == {("ev", "ts"), ("ev", "category")}
    element = controls[("ev", "ts")]
    assert isinstance(element, SyncedElement) and element.widget is m.controls()[("ev", "ts")]
    assert filter_controls(m)[0][("ev", "ts")] is element  # wrapped once
    assert changed() == 0
    t = element.widget
    lo, hi = t.domain
    _view_writes(t, selection=[lo, lo + (hi - lo) / 2])
    assert changed() == 1 and element.value == [lo, lo + (hi - lo) / 2]

    panel, changed2 = filter_options(m)
    assert changed2 is changed and type(panel).__name__ == "accordion"

    mode = synced_select({"A": "a", "B": "b"})
    assert mode.value == "a"
    mode.value = "b"  # from Python
    assert mode.value == "b" and mode.widget.value == "b"


def test_synced_range_is_a_time_brush_without_a_filter():
    from datetime import timedelta

    from mapso.ui.marimo import synced_range

    t0 = datetime(2023, 6, 1)
    hours = [t0 + timedelta(hours=h) for h in range(48)]
    window = synced_range(hours, range(48), width=timedelta(hours=1), label="per hour")
    t = window.widget
    assert t.kind == "time" and t.domain[1] - t.domain[0] == 48 * 3600e3
    assert window.value == (t0, t0 + timedelta(hours=48))  # no brush: the whole axis
    _view_writes(t, selection=[to_wire(hours[2], True), to_wire(hours[5], True)])
    assert window.value == (hours[2], hours[5])
    window.set_bars([1] * 48, current=[0] * 48, label="km")
    assert t.label == "km" and t.bins["count"][0] == 1 and t.current["x"] == t.bins["x"]
    assert window.value == (hours[2], hours[5])  # the brush survives new bars
    window.value = None
    assert t.selection is None and not window.brushed
    assert t.snap is None  # free brushing unless asked


def test_synced_range_snaps_to_its_bins():
    from datetime import timedelta

    from mapso.ui.marimo import synced_range

    hours = [datetime(2023, 6, 1) + timedelta(hours=h) for h in range(24)]
    window = synced_range(hours, range(24), width=timedelta(hours=1), snap=True)
    assert window.widget.snap == 3600e3  # the bin width, in wire units (ms)
    window.value = (hours[1], hours[3])
    assert window.brushed


def test_wire_round_trips():
    assert from_wire(to_wire(datetime(2021, 5, 6, 7, 8, 9), True), datetime(2020, 1, 1)) == datetime(2021, 5, 6, 7, 8, 9)
    assert from_wire(to_wire(date(2021, 5, 6), True), date(2020, 1, 1)) == date(2021, 5, 6)
    assert from_wire(to_wire(12, False), 0) == 12.0
    assert to_wire(datetime(1970, 1, 2), True) == 86400e3


def test_add_filter_label_heads_the_control(countries_df):
    m = Map()
    m.add_data("countries", countries_df)
    m.add_filter("countries", "continent", filter_type="multiselect", label="Continent")
    assert m.controls()[("countries", "continent")].label == "Continent"


def test_category_totals_of_a_dimension_come_exact_from_the_coarsest_tile(m):
    """A dimension's whole-dataset counts are read from the coarsest tile (the small file the
    first render already read) and equal the full-resolution counts."""
    source = m.sources["ev"]
    assert "category" in source.layout.dimensions and source.layout.zoom_levels
    read, *_ = m._crossfilter_read("ev", "ev_category_multiselect", static=True)
    assert source.layout.parquet_files[min(source.layout.zoom_levels)] in read
    c = m.controls()[("ev", "category")]
    full = dict(m.duckdb_con.sql(
        f"SELECT category, count(*) FROM read_parquet('{source._parquet_files['full']}') "
        "GROUP BY 1").fetchall())
    assert {o["value"]: o["count"] for o in c.options} == full


def test_add_filter_names_a_missing_column(countries_df):
    m = Map()
    m.add_data("countries", countries_df)
    with pytest.raises(KeyError, match="no column 'nope'.*continent"):
        m.add_filter("countries", "nope", filter_type="multiselect")
