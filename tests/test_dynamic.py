"""Dynamic sources (add_dynamic_data / set_data): data replaced at any time, before or
after the map is shown, and selectable like a built source."""

import polars as pl
import pytest

from mapso.map import Map

BOX = "POLYGON ((0 49, 2.5 49, 2.5 51.5, 0 51.5, 0 49))"


def _points(n0=0):
    return pl.DataFrame({"lon": [1.0, 2.0, 3.0], "lat": [50.0, 51.0, 52.0],
                         "v": [n0 + 1, n0 + 2, n0 + 3]})


def _click(m, lng, lat):
    m.handle_update({"type": "change", "name": "clicked", "new": {"lng": lng, "lat": lat}})


@pytest.mark.parametrize("render", ["mvt", "geojson"])
def test_set_data_before_and_after_show(render):
    m = Map(render=render)
    m.add_dynamic_data("d")
    m.add_layer("d", "circle")
    m.set_data("d", _points())  # before show(): used to raise AttributeError ('m')
    widget = m.show()
    sources = widget.snapshot()["sources"]
    # the layer's GeoJSON source carries the data set before the map was shown
    assert len(sources["d_circle_layer"]["data"]["features"]) == 3
    m.set_data("d", _points().head(1))
    assert len(widget.snapshot()["sources"]["d_circle_layer"]["data"]["features"]) == 1


def test_initial_data_and_bounds_selection():
    m = Map()
    m.add_dynamic_data("d", _points(), selected_by="bounds")
    m.add_layer("d", "circle")
    m.bounds_wkt = BOX
    # both kinds read the one resolution a dynamic source has
    assert sorted(m.get_data_in_bounds("d").pl()["v"]) == [1, 2]
    assert sorted(m.get_data_in_bounds("d", full_resolution=True).pl()["v"]) == [1, 2]
    m.set_data("d", _points(10))
    assert sorted(m.get_data_in_bounds("d").pl()["v"]) == [11, 12]


def test_click_and_polygon_selection():
    m = Map()
    m.add_dynamic_data("d", selected_by=["click", "polygon"])
    m.add_layer("d", "circle")
    m.set_data("d", _points())
    m.current_zoom = 10
    _click(m, 2.0, 51.0)
    clicked = m.get_clicked_data("d").pl()
    assert clicked["v"].to_list() == [2]
    assert clicked["geom"][0].upper().startswith("POINT")

    m.handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": {
                         "type": "Polygon",
                         "coordinates": [[[0, 49], [2.5, 49], [2.5, 51.5], [0, 51.5], [0, 49]]]}}]})
    assert sorted(m.get_data_in_polygon("d", "p1").pl()["v"]) == [1, 2]
    # a polygon drawn earlier sees the new data
    m.set_data("d", _points(10))
    assert sorted(m.get_data_in_polygon("d", "p1").pl()["v"]) == [11, 12]


def test_selection_before_data_raises_clearly():
    m = Map()
    m.add_dynamic_data("d", selected_by="click")
    m.new_click = (1.0, 50.0)
    m.current_zoom = 10
    with pytest.raises(ValueError, match="no data yet"):
        m.get_clicked_data("d")


def test_empty_data():
    m = Map()
    m.add_dynamic_data("d", selected_by="bounds")
    m.add_layer("d", "circle")
    m.set_data("d", _points().head(0))
    m.bounds_wkt = BOX
    assert m.get_data_in_bounds("d").pl().height == 0
