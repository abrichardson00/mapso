from testutil import AGG_POLICY, SEA_POLY, SEA_WKT


def test_polygon_selection_centroid_is_a_point(fields_df):
    from map_package.map import Map

    m = Map()
    m.add_data("fields", fields_df, selected_by=["polygon"])
    m.add_layer("fields", "fill")
    m.current_zoom = 12
    m.bounds_wkt = SEA_WKT

    m.handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": SEA_POLY}]})

    sel = m.get_data_in_polygon("fields", "p1").pl()
    assert len(sel) > 0
    # geometry is the clipped polygon; centroid is a real point (regression: they were
    # once both set to the clipped polygon)
    assert str(sel["geom"][0]).upper().startswith(("POLYGON", "MULTIPOLYGON"))
    assert str(sel["centroid"][0]).upper().startswith("POINT")


def test_delete_polygon_cleans_up(fields_df):
    from map_package.map import Map

    m = Map()
    m.add_data("fields", fields_df, selected_by=["polygon"])
    m.add_layer("fields", "fill")
    m.current_zoom = 12
    m.bounds_wkt = SEA_WKT

    m.handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": SEA_POLY}]})
    assert "p1" in m.data_in_drawn_polygons["fields"]

    # regression: this used to raise AttributeError (wrong method name)
    m.handle_update({"type": "change", "name": "draw_features_deleted", "new": [{"id": "p1"}]})
    assert "p1" not in m.drawn_polygons
    assert "p1" not in m.data_in_drawn_polygons["fields"]


def test_get_data_in_bounds_is_always_a_relation(countries_df):
    from duckdb import DuckDBPyRelation

    from map_package.map import Map

    m = Map()
    m.add_data("countries", countries_df, selected_by=["bounds"])
    m.add_layer("countries", "circle")
    m.add_filter("countries", "longitude")

    # before any interaction
    assert isinstance(m.get_data_in_bounds("countries"), DuckDBPyRelation)

    m.show()  # build the widget so refetch/re-render paths can push data to it

    # after a map move
    bounds = {"_sw": {"lng": -180, "lat": -85}, "_ne": {"lng": 180, "lat": 85}}
    m.handle_update({"type": "change", "name": "view_state",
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

    from map_package.map import Map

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
    assert len(m.get_data_in_selected_polygons("countries").pl()) == 0
    assert len(m.get_data_in_not_selected_polygons("countries").pl()) == 0


def test_getters_without_source_name_return_dicts(countries_df):
    from duckdb import DuckDBPyRelation

    from map_package.map import Map

    m = Map()
    m.add_data("countries", countries_df, selected_by=["polygon", "bounds"])
    m.add_layer("countries", "circle")

    # bounds getter used to raise when source_name was omitted; now mirrors the polygon one
    bounds = m.get_data_in_bounds()
    assert set(bounds) == {"countries"}
    assert isinstance(bounds["countries"], DuckDBPyRelation)
    assert len(bounds["countries"].pl()) == 0  # empty pre-interaction, correct schema

    polys = m.get_data_in_polygons()
    assert set(polys) == {"countries"}
    assert isinstance(polys["countries"], DuckDBPyRelation)


def test_polygon_selection_resolution_and_stability():
    from map_package.map import Map
    from map_package import synthetic

    df = synthetic.clustered_points(n=2000, clusters=6)
    m = Map()
    m.add_data("pts", df, selected_by=["polygon"], storage="cube", simplification=AGG_POLICY)
    m.add_layer("pts", "circle")
    m.show()
    src = m.sources["pts"]
    assert src.max_zoom_simplified > 0  # need an aggregated level to contrast against

    poly = {"type": "Polygon",
            "coordinates": [[[-180, -85], [-180, 85], [180, 85], [180, -85], [-180, -85]]]}
    m.current_zoom = src.min_zoom_simplified
    m.bounds_wkt = "POLYGON((-180 -85, -180 85, 180 85, 180 -85, -180 -85))"
    m.handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": poly}]})

    full = m.get_data_in_polygon("pts", "p1").pl()                        # default: full resolution
    approx = m.get_data_in_polygon("pts", "p1", full_resolution=False).pl()

    assert len(full) > len(approx)                       # full-res has more rows than binned
    assert int(full["n_geoms_aggregated"].sum()) == len(df)   # every underlying feature present

    # bounds-independence: panning to a tiny viewport must NOT change the polygon selection
    m.bounds_wkt = "POLYGON((0 0, 0 1, 1 1, 1 0, 0 0))"
    assert len(m.get_data_in_polygon("pts", "p1").pl()) == len(full)


def test_bounds_selection_full_resolution_flag():
    from map_package.map import Map
    from map_package import synthetic

    df = synthetic.clustered_points(n=2000, clusters=6)
    m = Map()
    m.add_data("pts", df, selected_by=["bounds"], storage="cube", simplification=AGG_POLICY)
    m.add_layer("pts", "circle")
    m.show()
    src = m.sources["pts"]
    assert src.max_zoom_simplified > 0

    m.handle_update({"type": "change", "name": "view_state",
                     "new": {"zoom": src.min_zoom_simplified,
                             "bounds": {"_sw": {"lng": -180, "lat": -85}, "_ne": {"lng": 180, "lat": 85}}}})

    approx = m.get_data_in_bounds("pts").pl()                       # default: current-zoom approximation
    full = m.get_data_in_bounds("pts", full_resolution=True).pl()   # underlying features in view

    assert len(full) > len(approx)
    assert int(full["n_geoms_aggregated"].sum()) == len(df)


def test_filter_change_refetches_selection(countries_df):
    from map_package.map import Map
    from map_package.map.helpers import GLOBAL_MAP_BOUNDS_WKT

    m = Map()
    m.add_data("countries", countries_df, selected_by=["polygon"])
    m.add_layer("countries", "circle")
    m.add_filter("countries", "longitude")
    m.current_zoom = 12
    m.bounds_wkt = GLOBAL_MAP_BOUNDS_WKT

    m.drawn_polygons["p1"] = "POLYGON((-180 -85, -180 85, 180 85, 180 -85, -180 -85))"
    m._update_selection_data(polygon_id="p1")
    n_all = len(m.get_data_in_polygon("countries", "p1").pl())

    # narrow the longitude filter to the western hemisphere and refetch
    flt = next(iter(m.filters["countries"].values()))
    flt.range_lower, flt.range_upper = -180.0, 0.0
    m._update_selection_data(source_name="countries", polygon_id="p1")
    n_west = len(m.get_data_in_polygon("countries", "p1").pl())

    assert 0 < n_west < n_all
