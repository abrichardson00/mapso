from conftest import SEA_POLY, SEA_WKT


def test_polygon_selection_centroid_is_a_point(fields_df):
    from map import Map

    m = Map()
    m.add_data("fields", fields_df, selected_by=["polygon"])
    m.add_layer("fields", "fill")
    m.current_zoom = 12
    m.bounds_wkt = SEA_WKT

    m.handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": SEA_POLY}]})

    sel = m.get_data_in_polygon("fields", "p1")
    assert len(sel) > 0
    # geometry is the clipped polygon; centroid is a real point (regression: they were
    # once both set to the clipped polygon)
    assert str(sel["geom"][0]).upper().startswith(("POLYGON", "MULTIPOLYGON"))
    assert str(sel["centroid"][0]).upper().startswith("POINT")


def test_delete_polygon_cleans_up(fields_df):
    from map import Map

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


def test_filter_change_refetches_selection(countries_df):
    from map import Map
    from map.helpers import GLOBAL_MAP_BOUNDS_WKT

    m = Map()
    m.add_data("countries", countries_df, selected_by=["polygon"])
    m.add_layer("countries", "circle")
    m.add_filter("countries", "longitude")
    m.current_zoom = 12
    m.bounds_wkt = GLOBAL_MAP_BOUNDS_WKT

    m.drawn_polygons["p1"] = "POLYGON((-180 -85, -180 85, 180 85, 180 -85, -180 -85))"
    m._update_selection_data(polygon_id="p1")
    n_all = len(m.get_data_in_polygon("countries", "p1"))

    # narrow the longitude filter to the western hemisphere and refetch
    flt = next(iter(m.filters["countries"].values()))
    flt.range_lower, flt.range_upper = -180.0, 0.0
    m._update_selection_data(source_name="countries", polygon_id="p1")
    n_west = len(m.get_data_in_polygon("countries", "p1"))

    assert 0 < n_west < n_all
