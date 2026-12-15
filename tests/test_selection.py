import polars as pl
import pytest

from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT
from testutil import AGG_POLICY, SEA_POLY, SEA_WKT


def _click(m, lng, lat):
    """Feed a maplibre `clicked` trait change through the same path the widget uses."""
    m._handle_update({"type": "change", "name": "clicked", "new": {"lng": lng, "lat": lat}})


def test_polygon_selection_centroid_is_a_point(country_polygons_df):
    from mapso.map import Map

    m = Map()
    m.add_data("fields", country_polygons_df, selected_by=["polygon"])
    m.add_layer("fields", "fill")
    m.current_zoom = 12
    m.bounds_wkt = SEA_WKT

    m._handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": SEA_POLY}]})

    sel = m._get_data_in_polygon("fields", "p1").pl()
    assert len(sel) > 0
    # geometry is the clipped polygon; centroid is a real point (regression: they were
    # once both set to the clipped polygon)
    assert str(sel["geom"][0]).upper().startswith(("POLYGON", "MULTIPOLYGON"))
    assert str(sel["centroid"][0]).upper().startswith("POINT")


def test_delete_polygon_cleans_up(country_polygons_df):
    from mapso.map import Map

    m = Map()
    m.add_data("fields", country_polygons_df, selected_by=["polygon"])
    m.add_layer("fields", "fill")
    m.current_zoom = 12
    m.bounds_wkt = SEA_WKT

    m._handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": SEA_POLY}]})
    assert "p1" in m.data_in_drawn_polygons["fields"]

    # regression: this used to raise AttributeError (wrong method name)
    m._handle_update({"type": "change", "name": "draw_features_deleted", "new": [{"id": "p1"}]})
    assert "p1" not in m.drawn_polygons
    assert "p1" not in m.data_in_drawn_polygons["fields"]


def test_get_data_in_bounds_is_always_a_relation(countries_df):
    from duckdb import DuckDBPyRelation

    from mapso.map import Map

    m = Map()
    m.add_data("countries", countries_df, selected_by=["bounds"])
    m.add_layer("countries", "circle")
    m.add_filter("countries", "longitude")

    # before any interaction
    assert isinstance(m.get_data_in_bounds("countries"), DuckDBPyRelation)

    m.show()  # build the widget so refetch/re-render paths can push data to it

    # after a map move
    bounds = {"_sw": {"lng": -180, "lat": -85}, "_ne": {"lng": 180, "lat": 85}}
    m._handle_update({"type": "change", "name": "view_state",
                     "new": {"zoom": 2.0, "bounds": bounds}})
    assert isinstance(m.get_data_in_bounds("countries"), DuckDBPyRelation)

    # after a filter change (regression: this path used to return a polars frame)
    m._update_filter_property("countries", next(iter(m.filters["countries"])),
                              {"range_lower": -180.0, "range_upper": 0.0})
    sel = m.get_data_in_bounds("countries")
    assert isinstance(sel, DuckDBPyRelation)
    # and the filter actually took effect
    assert sel.pl()["longitude"].max() <= 0.0


def test_empty_selection_is_zero_rows_with_schema(countries_df):
    from duckdb import DuckDBPyRelation

    from mapso.map import Map

    m = Map()
    m.add_data("countries", countries_df, selected_by=["polygon", "bounds"])
    m.add_layer("countries", "circle")

    # nothing drawn -> a real relation with 0 rows, NOT None, carrying the selection schema
    rel = m.get_data_in_polygons("countries")
    assert isinstance(rel, DuckDBPyRelation)
    pdf = rel.pl()
    assert len(pdf) == 0
    assert {"geom", "centroid"}.issubset(pdf.columns)
    # 0-row schema survives conversion to polars AND pandas
    assert list(rel.df().columns) == list(pdf.columns)

    # selected / not-selected variants are empty relations too
    assert len(m._get_data_in_selected_polygons("countries").pl()) == 0
    assert len(m._get_data_in_not_selected_polygons("countries").pl()) == 0


def test_getters_without_source_name_return_dicts(countries_df):
    from duckdb import DuckDBPyRelation

    from mapso.map import Map

    m = Map()
    m.add_data("countries", countries_df, selected_by=["polygon", "bounds"])
    m.add_layer("countries", "circle")

    # bounds getter used to raise when source_name was omitted; now mirrors the polygon one
    bounds = m.get_data_in_bounds()
    assert set(bounds) == {"countries"}
    assert isinstance(bounds["countries"], DuckDBPyRelation)
    # pre-interaction: full resolution (the default) covers the whole world, the
    # current-zoom approximation is empty with the correct schema
    assert len(bounds["countries"].pl()) == len(countries_df)
    assert len(m.get_data_in_bounds(full_resolution=False)["countries"].pl()) == 0

    polys = m.get_data_in_polygons()
    assert set(polys) == {"countries"}
    assert isinstance(polys["countries"], DuckDBPyRelation)


def test_polygon_selection_resolution_and_stability():
    from mapso import synthetic
    from mapso.map import Map

    df = synthetic.clustered_points(n=2000, clusters=6)
    m = Map()
    m.add_data("pts", df, selected_by=["polygon"], storage="geoparquet", simplification=AGG_POLICY)
    m.add_layer("pts", "circle")
    m.show()
    src = m.sources["pts"]
    assert src.max_zoom_simplified > 0  # need an aggregated level to contrast against

    poly = {"type": "Polygon",
            "coordinates": [[[-180, -85], [-180, 85], [180, 85], [180, -85], [-180, -85]]]}
    m.current_zoom = src.min_zoom_simplified
    m.bounds_wkt = "POLYGON((-180 -85, -180 85, 180 85, 180 -85, -180 -85))"
    m._handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": poly}]})

    full = m._get_data_in_polygon("pts", "p1").pl()                        # default: full resolution
    approx = m._get_data_in_polygon("pts", "p1", full_resolution=False).pl()

    assert len(full) > len(approx)                       # full-res has more rows than binned
    assert int(full["n_geoms_aggregated"].sum()) == len(df)   # every underlying feature present

    # bounds-independence: panning to a tiny viewport must NOT change the polygon selection
    m.bounds_wkt = "POLYGON((0 0, 0 1, 1 1, 1 0, 0 0))"
    assert len(m._get_data_in_polygon("pts", "p1").pl()) == len(full)


def test_bounds_selection_full_resolution_flag():
    from mapso import synthetic
    from mapso.map import Map

    df = synthetic.clustered_points(n=2000, clusters=6)
    m = Map()
    m.add_data("pts", df, selected_by=["bounds"], storage="geoparquet", simplification=AGG_POLICY)
    m.add_layer("pts", "circle")
    m.show()
    src = m.sources["pts"]
    assert src.max_zoom_simplified > 0

    m._handle_update({"type": "change", "name": "view_state",
                     "new": {"zoom": src.min_zoom_simplified,
                             "bounds": {"_sw": {"lng": -180, "lat": -85}, "_ne": {"lng": 180, "lat": 85}}}})

    approx = m.get_data_in_bounds("pts", full_resolution=False).pl()  # current-zoom approximation
    full = m.get_data_in_bounds("pts").pl()                           # default: features in view

    assert len(full) > len(approx)
    assert int(full["n_geoms_aggregated"].sum()) == len(df)


def test_filter_change_refetches_selection(countries_df):
    from mapso.map import Map
    from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT

    m = Map()
    m.add_data("countries", countries_df, selected_by=["polygon"])
    m.add_layer("countries", "circle")
    m.add_filter("countries", "longitude")
    m.current_zoom = 12
    m.bounds_wkt = GLOBAL_MAP_BOUNDS_WKT

    m.drawn_polygons["p1"] = "POLYGON((-180 -85, -180 85, 180 85, 180 -85, -180 -85))"
    m._update_selection_data(polygon_id="p1")
    n_all = len(m._get_data_in_polygon("countries", "p1").pl())

    # narrow the longitude filter to the western hemisphere and refetch
    flt = next(iter(m.filters["countries"].values()))
    flt.range_lower, flt.range_upper = -180.0, 0.0
    m._update_selection_data(source_name="countries", polygon_id="p1")
    n_west = len(m._get_data_in_polygon("countries", "p1").pl())

    assert 0 < n_west < n_all


# ---- click selection (the feature at the last map click) ---------------------------


def test_click_selection_before_any_click_is_zero_rows_with_schema(countries_df):
    from duckdb import DuckDBPyRelation

    from mapso.map import Map

    m = Map()
    m.add_data("countries", countries_df, selected_by=["click"])
    m.current_zoom = 3

    # no click yet -> a real 0-row relation (NOT an error), like get_data_in_polygons
    # before anything is drawn
    rel = m.get_clicked_data("countries")
    assert isinstance(rel, DuckDBPyRelation)
    pdf = rel.pl()
    assert len(pdf) == 0
    assert {"geom", "centroid", "Country"}.issubset(pdf.columns)

    # dict form is empty relations too
    res = m.get_clicked_data()
    assert set(res) == {"countries"}
    assert len(res["countries"].pl()) == 0


def test_click_selection_requires_click_selectable_source(countries_df):
    from mapso.map import Map

    m = Map()
    m.add_data("countries", countries_df, selected_by=["polygon"])
    m.current_zoom = 3
    _click(m, 2.79, 46.57)
    with pytest.raises(ValueError, match="click-selectable"):
        m.get_clicked_data("countries")


def test_click_selection_returns_clicked_feature_first(countries_df):
    from mapso.map import Map

    m = Map()
    m.add_data("countries", countries_df, selected_by=["click"])
    m.add_layer("countries", "circle")
    m.current_zoom = 3
    m.bounds_wkt = GLOBAL_MAP_BOUNDS_WKT

    # click exactly on France's centroid point
    row = countries_df.filter(pl.col("Country") == "France").row(0, named=True)
    _click(m, row["longitude"], row["latitude"])

    sel = m.get_clicked_data("countries").pl()
    assert len(sel) >= 1
    assert sel["Country"][0] == "France"  # nearest to the click is first
    assert {"geom", "centroid"}.issubset(sel.columns)
    assert str(sel["geom"][0]).upper().startswith("POINT")


def test_click_selection_empty_is_zero_rows_with_schema(countries_df):
    from duckdb import DuckDBPyRelation

    from mapso.map import Map

    m = Map()
    m.add_data("countries", countries_df, selected_by=["click"])
    m.add_layer("countries", "circle")
    m.current_zoom = 3
    m.bounds_wkt = GLOBAL_MAP_BOUNDS_WKT

    # open ocean, far from any country point -> 0 rows, correct schema
    _click(m, -170.0, -45.0)
    rel = m.get_clicked_data("countries")
    assert isinstance(rel, DuckDBPyRelation)
    pdf = rel.pl()
    assert len(pdf) == 0
    assert {"geom", "centroid", "Country"}.issubset(pdf.columns)
    # 0-row schema survives conversion to polars AND pandas
    assert list(rel.df().columns) == list(pdf.columns)


def test_click_selection_within_meters_override():
    from mapso import synthetic
    from mapso.map import Map

    df = synthetic.grid_points(nx=15, ny=15)  # spacing ~14.3 lon / ~5.7 lat degrees
    m = Map()
    m.add_data("pts", df, selected_by=["click"])
    m.current_zoom = 5
    m.bounds_wkt = GLOBAL_MAP_BOUNDS_WKT

    # click exactly on a grid point -> that point is the only one in range
    _click(m, 0.0, 0.0)
    sel = m.get_clicked_data("pts").pl()
    assert len(sel) == 1
    assert sel["geom"][0] == "POINT (0 0)"

    # (2,2) is off-grid: the default (screen-pixel) radius at z5 is too small to reach the
    # nearest point (~310 km), an explicit radius reaches it
    _click(m, 2.0, 2.0)
    assert len(m.get_clicked_data("pts").pl()) == 0
    sel = m.get_clicked_data("pts", within_meters=350_000).pl()
    assert len(sel) == 1
    assert sel["geom"][0] == "POINT (0 0)"


def test_click_selection_full_resolution_flag():
    import re

    import numpy as np

    from mapso import synthetic
    from mapso.map import Map

    df = synthetic.clustered_points(n=2000, clusters=6)
    m = Map()
    m.add_data("pts", df, selected_by=["click"], storage="parquet", simplification=AGG_POLICY)
    m.add_layer("pts", "circle")
    m.show()
    src = m.sources["pts"]
    assert src.max_zoom_simplified > 0  # need an aggregated level to contrast against

    # click at the densest point of the data, while viewing the coarsest tile
    coords = [re.match(r"POINT \(([-\d.]+) ([-\d.]+)\)", g) for g in df["geom"].to_list()]
    lng = np.array([float(c.group(1)) for c in coords])
    lat = np.array([float(c.group(2)) for c in coords])
    close = (np.abs(lng[:, None] - lng[None, :]) < 5) & (np.abs(lat[:, None] - lat[None, :]) < 5)
    i = int(close.sum(axis=1).argmax())

    m.current_zoom = src.min_zoom_simplified
    m.bounds_wkt = GLOBAL_MAP_BOUNDS_WKT
    _click(m, float(lng[i]), float(lat[i]))

    full = m.get_clicked_data("pts").pl()                       # default: full resolution
    approx = m.get_clicked_data("pts", full_resolution=False).pl()

    assert len(approx) >= 1
    assert len(full) > len(approx)   # the raw points inside the pick radius vs the bins


def test_click_selection_honours_filters(countries_df):
    from mapso.map import Map

    m = Map()
    m.add_data("countries", countries_df, selected_by=["click"])
    m.add_layer("countries", "circle")
    m.add_filter("countries", "longitude")
    m.current_zoom = 3
    m.bounds_wkt = GLOBAL_MAP_BOUNDS_WKT

    row = countries_df.filter(pl.col("Country") == "France").row(0, named=True)
    _click(m, row["longitude"], row["latitude"])
    assert len(m.get_clicked_data("countries").pl()) >= 1

    # push the longitude range past France -> it drops out of the click selection too
    flt = next(iter(m.filters["countries"].values()))
    flt.range_lower, flt.range_upper = row["longitude"] + 0.1, 180.0
    assert len(m.get_clicked_data("countries").pl()) == 0


def test_get_clicked_data_without_source_name_returns_dict(countries_df):
    from duckdb import DuckDBPyRelation

    from mapso.map import Map

    m = Map()
    m.add_data("countries", countries_df, selected_by=["click"])
    m.current_zoom = 3
    _click(m, 2.79, 46.57)

    res = m.get_clicked_data()
    assert set(res) == {"countries"}
    assert isinstance(res["countries"], DuckDBPyRelation)
    assert res["countries"].pl()["Country"][0] == "France"


# ---- the selection geometries themselves (as WKT), not the data in them ---------------


def test_get_bounds_polygon(countries_df):
    from mapso.map import Map
    from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT

    m = Map()
    m.add_data("countries", countries_df, selected_by=["bounds"])
    m.add_layer("countries", "circle")

    # no view yet -> the whole-world bounds (the same fallback get_data_in_bounds uses)
    assert m._get_bounds_polygon() == GLOBAL_MAP_BOUNDS_WKT

    # once the viewport is known -> the actual viewport
    m.bounds_wkt = "POLYGON((-10 40, -10 60, 20 60, 20 40, -10 40))"
    assert m._get_bounds_polygon() == "POLYGON((-10 40, -10 60, 20 60, 20 40, -10 40))"


def test_get_selected_polygon_and_selection_polygons(countries_df):
    from mapso.map import Map

    p2_poly = {"type": "Polygon",
               "coordinates": [[[125, 0], [125, 10], [135, 10], [135, 0], [125, 0]]]}

    m = Map()
    m.add_data("countries", countries_df, selected_by=["polygon"])
    m.add_layer("countries", "fill")
    m.current_zoom = 12
    m.bounds_wkt = SEA_WKT

    # nothing drawn yet -> all three are empty
    assert m._get_selected_polygon() == []
    assert m._get_not_selected_polygons() == []
    assert m._get_selection_polygons() == []

    # draw two polygons
    m._handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": SEA_POLY}]})
    m._handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p2", "geometry": p2_poly}]})
    assert m._get_selection_polygons() == [m.drawn_polygons["p1"], m.drawn_polygons["p2"]]

    # select p1 -> it is the selected one, p2 the not-selected one (a partition of drawn)
    m._handle_update({"type": "change", "name": "draw_features_selected",
                     "new": [{"id": "p1", "geometry": SEA_POLY}]})
    assert m._get_selected_polygon() == [m.drawn_polygons["p1"]]
    assert m._get_not_selected_polygons() == [m.drawn_polygons["p2"]]
    # the returned WKT is exactly what was drawn, and a POLYGON
    assert m._get_selected_polygon()[0].upper().startswith("POLYGON")
    assert sorted(m._get_selected_polygon() + m._get_not_selected_polygons()) \
        == sorted(m._get_selection_polygons())


def test_full_resolution_bounds_selection_is_never_budgeted():
    # get_data_in_bounds(full_resolution=True) is a data query: a viewport denser than the
    # render's feature budget must still return every feature, not the coarser tile a
    # render would step to (4.6M road segments came back as 4k aggregated bins)
    from mapso import synthetic
    from mapso.map import Map

    df = synthetic.uniform_points(n=3000, bbox=(-10, 35, 30, 65))
    m = Map()
    m.add_data("pts", df, selected_by=["bounds"], simplification=AGG_POLICY)
    m.add_layer("pts", "circle")
    m.sources["pts"].RENDER_FEATURE_BUDGET = 100
    m._handle_update({"type": "change", "name": "view_state", "new": {
        "zoom": 4, "bounds": {"_sw": {"lng": -30, "lat": 30}, "_ne": {"lng": 40, "lat": 70}}}})
    assert len(m.get_data_in_bounds("pts", full_resolution=True).pl()) == 3000


# ---- get_selection: one call for every selection mode ---------------------------------


def _selectable_map(countries_df, selected_by=("bounds", "polygon", "click")):
    from mapso.map import Map

    m = Map()
    m.add_data("countries", countries_df, selected_by=list(selected_by))
    m.add_layer("countries", "circle")
    m.current_zoom = 12
    m.bounds_wkt = GLOBAL_MAP_BOUNDS_WKT
    m._update_selection_data()
    return m


def test_selection_is_the_mode_picked_never_what_was_done_last(countries_df):
    m = _selectable_map(countries_df)
    assert m._selection_modes("countries") == ["viewport", "polygons", "click"]
    assert m._selection_scope("countries") == "viewport"
    every = m.get_selection("countries").pl()
    assert len(every) == len(m.get_data_in_bounds("countries", full_resolution=True).pl()) > 0

    # a click or a drawn polygon does not move the selection off the viewport (there is
    # no "auto" mode: a stray click used to pin it to that click)
    _click(m, 2.35, 48.85)
    m._handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": SEA_POLY}]})
    assert m._selection_scope("countries") == "viewport"
    assert m._selection_scope("countries", "polygons") == "polygons"
    assert m.get_selection("countries", "polygons").pl().equals(
        m.get_data_in_polygons("countries").pl())
    with pytest.raises(ValueError, match="unknown selection mode"):
        m._selection_scope("countries", "auto")


def test_selection_modes_follow_selected_by(countries_df):
    m = _selectable_map(countries_df, selected_by=["bounds", "click"])
    assert m._selection_modes("countries") == ["viewport", "click"]
    m.drawn_polygons["p1"] = SEA_WKT
    assert m._selection_scope("countries") == "viewport"  # polygons aren't on offer
    with pytest.raises(ValueError, match="selected_by"):
        m.get_selection("countries", "polygons")
    with pytest.raises(ValueError, match="unknown selection mode"):
        m._selection_scope("countries", "lasso")


def test_selection_mode_control_offers_the_sources_modes(countries_df):
    m = _selectable_map(countries_df, selected_by=["bounds", "polygon"])
    control = m.selection_mode_control("countries", value="viewport")
    assert [o["value"] for o in control.options] == ["viewport", "polygons"]
    assert control.value == "viewport"
    assert m.selection_mode_control("countries") is control  # created once

    only = _selectable_map(countries_df, selected_by=["click"])
    lone = only.selection_mode_control("countries")
    assert [o["value"] for o in lone.options] == ["click"] and lone.value == "click"


def test_marimo_selection_mode_control_is_one_element(countries_df):
    from mapso.ui.marimo import MarimoMap

    m = MarimoMap()
    m.add_data("countries", countries_df, selected_by=["bounds", "polygon", "click"])
    element = m.selection_mode_control("countries")
    assert m.selection_mode_control("countries") is element
    assert element.value == "viewport"
