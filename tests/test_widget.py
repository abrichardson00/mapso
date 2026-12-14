"""mapso.widget.MapWidget: the Python side owns the map state, and every view that mounts
gets all of it from one snapshot - whatever was added, updated or displayed before."""

from maplibre import LayerType
from maplibre.layer import Layer
from maplibre.sources import GeoJSONSource

from mapso.map import Map
from mapso.synthetic import uniform_points
from mapso.widget import MapWidget


def _fc(n):
    return {
        "type": "FeatureCollection",
        "features": [
            {"type": "Feature", "properties": {"i": i}, "geometry": {"type": "Point", "coordinates": [i, i]}}
            for i in range(n)
        ],
    }


def _capture(widget):
    sent = []
    widget.send = lambda content, buffers=None: sent.append(content)
    return sent


def _snapshot(widget, sent, view="v1"):
    widget._on_frontend_msg(widget, {"type": "ready", "view": view}, [])
    msg = sent[-1]
    assert msg["type"] == "snapshot" and msg["view"] == view
    return msg["state"]


def test_snapshot_holds_everything_added_before_a_view_mounts():
    w = MapWidget({"style": "s"}, height=300)
    sent = _capture(w)
    w.set_projection("mercator")
    w.add_control("FullscreenControl")
    w.add_mapbox_draw()
    w.add_layer(Layer(id="pts", type=LayerType.CIRCLE, source=GeoJSONSource(data=_fc(2)), paint={"circle-color": "red"}))
    w.add_tooltip("pts", template="{{ i }}")

    state = _snapshot(w, sent)
    assert w.height == "300px" and w.map_options == {"style": "s"}
    assert state["projection"] == "mercator"
    assert state["controls"] == [{"type": "FullscreenControl", "options": {}, "position": "top-right"}]
    assert state["draw"]["options"]["controls"] == {"polygon": True, "trash": True}
    # the inline source is hoisted to a named source, so set_data(layer_id) reaches it
    assert state["layers"] == [{"id": "pts", "type": "circle", "source": "pts", "paint": {"circle-color": "red"}, "layout": {}}]
    assert len(state["sources"]["pts"]["data"]["features"]) == 2
    assert state["tooltips"] == {"pts": "{{ i }}"}


def test_updates_land_in_the_snapshot_and_are_broadcast_as_ops():
    w = MapWidget()
    sent = _capture(w)
    w.add_layer({"id": "pts", "type": "circle", "source": {"type": "geojson", "data": _fc(1)}})
    w.set_data("pts", _fc(5))
    w.set_paint_property("pts", "circle-radius", 4)
    w.set_layout_property("pts", "visibility", "none")
    w.set_filter("pts", ["==", ["get", "i"], 1])

    assert [m["op"] for m in sent] == [
        "addSource", "addLayer", "setData", "setPaintProperty", "setLayoutProperty", "setFilter",
    ]
    state = _snapshot(w, sent)
    layer = state["layers"][0]
    assert len(state["sources"]["pts"]["data"]["features"]) == 5
    assert layer["paint"] == {"circle-radius": 4}
    assert layer["layout"] == {"visibility": "none"}
    assert layer["filter"] == ["==", ["get", "i"], 1]

    w.set_filter("pts", None)
    assert "filter" not in _snapshot(w, sent, "v2")["layers"][0]


def test_every_view_gets_its_own_snapshot():
    w = MapWidget()
    sent = _capture(w)
    w.add_source("a", {"type": "geojson", "data": _fc(1)})
    assert _snapshot(w, sent, "first")["sources"] == _snapshot(w, sent, "second")["sources"]


def test_before_id_orders_the_snapshot_like_maplibre():
    w = MapWidget()
    _capture(w)
    for name in ("a", "b"):
        w.add_layer({"id": name, "type": "circle", "source": "s"})
    w.add_layer({"id": "c", "type": "circle", "source": "s"}, before_id="b")
    assert list(w._layers) == ["a", "c", "b"]


def test_map_show_returns_a_populated_widget():
    m = Map(render="geojson")
    m.add_data("pts", uniform_points(300))
    m.add_layer("pts", "circle")
    w = m.show()
    sent = _capture(w)
    state = _snapshot(w, sent)
    assert isinstance(w, MapWidget)
    assert [layer["id"] for layer in state["layers"]] == ["pts_circle_layer"]
    assert "pts_circle_layer" in state["sources"] and "pts_circle_layer" in state["tooltips"]


def test_each_view_is_answered_once():
    # a view repeats "ready" until it hears back; repeats queued behind a long build must
    # not each trigger a full snapshot (every snapshot carries all the GeoJSON)
    w = MapWidget()
    sent = _capture(w)
    w.add_source("a", {"type": "geojson", "data": _fc(3)})
    for _ in range(5):
        w._on_frontend_msg(w, {"type": "ready", "view": "v1"}, [])
    w._on_frontend_msg(w, {"type": "ready", "view": "v2"}, [])
    assert [m["view"] for m in sent if m["type"] == "snapshot"] == ["v1", "v2"]


def test_layer_data_is_shipped_once():
    m = Map(render="geojson")
    m.add_data("pts", uniform_points(300))
    m.add_layer("pts", "circle")
    w = m.show()
    sent = _capture(w)
    # only the layer's own source: no unused named copies of the same GeoJSON
    assert list(_snapshot(w, sent)["sources"]) == ["pts_circle_layer"]


def test_map_options_reach_maplibre_over_mapsos_own():
    from mapso.map import Map

    m = Map(bounds=(-125, 32, -114, 42), map_options={"cooperativeGestures": True, "maxZoom": 14})
    m.show()
    opts = m.m.map_options
    assert opts["cooperativeGestures"] is True and opts["maxZoom"] == 14
    assert opts["bounds"] == [-125, 32, -114, 42] and "style" in opts


def test_draw_tool_can_be_left_out():
    from mapso.map import Map
    from mapso.ui.marimo import MarimoMap

    assert Map().show().snapshot()["draw"] is not None  # on by default
    assert Map(draw=False).show().snapshot()["draw"] is None
    assert MarimoMap(draw=False).m.snapshot()["draw"] is None


def test_view_bounds_follow_the_view():
    m = Map()
    assert m.view_bounds is None  # no view has reported one yet
    m.show().view_state = {
        "center": {"lng": 4.5, "lat": 52.0}, "zoom": 8,
        "bounds": {"_sw": {"lng": 3.123456, "lat": 51.5}, "_ne": {"lng": 5.987654, "lat": 52.5}},
    }
    assert m.view_bounds == (3.1235, 51.5, 5.9877, 52.5)
