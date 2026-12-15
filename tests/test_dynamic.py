"""Dynamic sources (add_dynamic_data / set_data): data replaced at any time, before or
after the map is shown, and selectable like a built source - with DuckDB's spatial
extension, and without it (shapely, as in Pyodide), which every test runs both ways."""

import json

import polars as pl
import pytest

import mapso.map.helpers as helpers
from mapso.map import Map

BOX = "POLYGON ((0 49, 2.5 49, 2.5 51.5, 0 51.5, 0 49))"


@pytest.fixture(autouse=True, params=["spatial", "shapely"])
def spatial(request, monkeypatch):
    """Run each test with the spatial extension and as if it had none (Pyodide)."""
    if request.param == "shapely":
        monkeypatch.setattr(helpers, "spatial_available", lambda: False)
    return request.param == "spatial"


def _points(n0=0):
    return pl.DataFrame({"lon": [1.0, 2.0, 3.0], "lat": [50.0, 51.0, 52.0],
                         "v": [n0 + 1, n0 + 2, n0 + 3]})


def _click(m, lng, lat):
    m._handle_update({"type": "change", "name": "clicked", "new": {"lng": lng, "lat": lat}})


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

    m._handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": {
                         "type": "Polygon",
                         "coordinates": [[[0, 49], [2.5, 49], [2.5, 51.5], [0, 51.5], [0, 49]]]}}]})
    assert sorted(m._get_data_in_polygon("d", "p1").pl()["v"]) == [1, 2]
    # a polygon drawn earlier sees the new data
    m.set_data("d", _points(10))
    assert sorted(m._get_data_in_polygon("d", "p1").pl()["v"]) == [11, 12]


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


def test_runs_on_the_requested_path(spatial):
    m = Map()
    m.add_dynamic_data("d", _points())
    assert m.sources["d"].spatial is spatial


@pytest.mark.parametrize("kind", ["wkt", "geometry", "line"])
def test_geometry_inputs(kind, tmp_path):
    """WKT text, a GeoParquet GEOMETRY column and start/end pairs, on both paths."""
    m = Map()
    if kind == "wkt":
        data = pl.DataFrame({"geometry": ["POINT (1 50)", "LINESTRING (0 0, 1 1)"], "v": [1, 2]})
    elif kind == "geometry":
        path = tmp_path / "g.parquet"
        con = Map().duckdb_con
        helpers.ensure_spatial(con)
        con.execute(f"""COPY (SELECT 1 AS v, ST_GeomFromText('POINT (1 50)') AS geometry
                             UNION ALL SELECT 2, ST_GeomFromText('POLYGON ((0 0, 1 0, 1 1, 0 0))'))
                        TO '{path}' (FORMAT parquet)""")
        data = str(path)
    else:
        data = pl.DataFrame({"start_lat": [50.0], "start_lon": [1.0], "end_lat": [51.0],
                             "end_lon": [2.0], "v": [1]})
    m.add_dynamic_data("d", data)
    features = m.sources["d"].data_geojson["features"]
    types = sorted(f["geometry"]["type"] for f in features)
    expected = {"wkt": ["LineString", "Point"], "geometry": ["Point", "Polygon"],
                "line": ["LineString"]}[kind]
    assert types == expected
    assert sorted(f["properties"]["v"] for f in features) == list(range(1, len(expected) + 1))


def test_both_paths_send_the_same_geojson(monkeypatch):
    def geojson():
        m = Map()
        m.add_dynamic_data("d", _points())
        src = m.sources["d"]
        drop = {"area"}  # the shapely path has no geodesic area
        strip = lambda fc: [  # noqa: E731
            {**f, "properties": {k: v for k, v in f["properties"].items() if k not in drop}}
            for f in fc["features"]]
        return json.dumps(strip(src.data_geojson)), json.dumps(strip(src.data_centroid_geojson))

    monkeypatch.setattr(helpers, "spatial_available", lambda: True)
    with_spatial = geojson()
    monkeypatch.setattr(helpers, "spatial_available", lambda: False)
    assert geojson() == with_spatial


def test_read_parquet_relation_feeds_set_data(tmp_path):
    path = tmp_path / "p.parquet"
    _points().write_parquet(path)
    m = Map()
    m.add_dynamic_data("d")
    rel = m.read_parquet(str(path))
    m.set_data("d", rel.filter("v >= 2"))
    assert sorted(f["properties"]["v"] for f in m.sources["d"].data_geojson["features"]) == [2, 3]


def test_text_layer_offset_and_halo():
    m = Map(render="geojson")
    m.add_dynamic_data("d", _points().with_columns(label=pl.lit("a")))
    layer = m.add_text_layer("d", text_by="label", offset=(0, 1.2), halo="rgba(0, 0, 0, 0.8)")
    widget = m.show()
    spec = next(lay for lay in widget.snapshot()["layers"] if lay["id"] == layer.name)
    assert spec["layout"]["text-offset"] == [0.0, 1.2]
    assert spec["layout"]["text-anchor"] == "top"
    assert spec["paint"]["text-halo-color"] == "rgba(0, 0, 0, 0.8)"


def test_text_layer_on_an_empty_first_frame():
    # the widget exists (and a view may be showing it) before the first set_data: the
    # label must already read the column, or MapLibre rejects the layer for good
    m = Map(render="geojson")
    m.add_dynamic_data("d")
    layer = m.add_text_layer("d", text_by="label")
    widget = m.show()
    # an empty first frame (a selection that is empty yet): its scan lists no `label`
    m.set_data("d", "SELECT 0 AS mmsi, '' AS label, 0.0 AS longitude, 0.0 AS latitude LIMIT 0")
    spec = next(lay for lay in widget.snapshot()["layers"] if lay["id"] == layer.name)
    assert spec["layout"]["text-field"] == ["get", "label"]


def test_layer_control_follows_set_data():
    # a dynamic source has no columns until data arrives: the layer control must then
    # offer them (and show the column a layer is already coloured by)
    m = Map(render="geojson")
    m.add_dynamic_data("d")
    m.add_circle_layer("d", color_by="v", name="dots")
    m.show()
    control = m.layer_control()
    # no data yet: the layer is still shown graded by its column
    assert control.layers[0]["color"]["by"] == "v"
    assert [o["value"] for o in control.layers[0]["color"]["by_options"]] == ["v"]
    m.set_data("d", _points())
    color = control.layers[0]["color"]
    assert color["by"] == "v"
    assert "v" in [o["value"] for o in color["by_options"]]


def test_read_parquet_file_list_with_hive_partitions(tmp_path):
    for part in ("a", "b"):
        (tmp_path / f"k={part}").mkdir()
        _points(10 if part == "b" else 0).write_parquet(tmp_path / f"k={part}" / "p.parquet")
    m = Map()
    rel = m.read_parquet([str(tmp_path / f"k={p}" / "p.parquet") for p in ("a", "b")],
                         hive_partitioning=True)
    assert sorted(rel.filter("k = 'b'").pl()["v"]) == [11, 12, 13]
    assert rel.aggregate("count(*)").fetchone()[0] == 6


def test_empty_data_keeps_its_columns():
    """An empty input keeps its columns, so a layer styled or labelled by one keeps
    working; None empties the source and keeps the columns it has."""
    m = Map()
    trips = m.add_dynamic_data("d", selected_by="bounds")
    m.set_data("d", "SELECT 0 AS v, '' AS label, 0.0 AS lon, 0.0 AS lat LIMIT 0")
    assert {"v", "label"} <= set(m.sources["d"].columns)
    m.set_data("d", _points())
    trips.clear()
    assert "v" in m.sources["d"].columns
    m.bounds_wkt = BOX
    assert m.get_data_in_bounds("d").pl().height == 0
    assert m.sources["d"].data_geojson["features"] == []
    # clearing a source that never had data is fine too
    m.add_dynamic_data("e").clear()


def test_add_dynamic_data_returns_a_handle():
    m = Map()
    handle = m.add_dynamic_data("d", selected_by="bounds")
    assert handle.name == "d"
    assert handle.set_data(_points()) is handle
    m.bounds_wkt = BOX
    assert sorted(m.get_data_in_bounds("d").pl()["v"]) == [1, 2]


def _drawn(m, pid, change="draw_features_created"):
    m._handle_update({"type": "change", "name": change, "new": [{"id": pid, "geometry": {
        "type": "Polygon",
        "coordinates": [[[0, 49], [2.5, 49], [2.5, 51.5], [0, 51.5], [0, 49]]]}}]})


def test_latest_selection_follows_the_last_gesture():
    m = Map()
    m.add_dynamic_data("d", _points(), selected_by=["click", "polygon"])
    m.current_zoom = 10
    seen = []
    m.on_selection("d", lambda rel: seen.append(
        (m._resolve_selection_mode("d", "latest"), sorted(rel.pl()["v"]))), mode="latest")
    # nothing selected yet: no rows
    assert m._latest_selection_mode("d") is None
    assert seen == [(None, [])]

    _click(m, 3.0, 52.0)
    _drawn(m, "p1")
    _click(m, 2.0, 51.0)
    assert seen[1:] == [("click", [3]), ("polygons", [1, 2]), ("click", [2])]

    # a pan changes neither: no call
    m._handle_update({"type": "change", "name": "view_state", "new": {
        "zoom": 4, "bounds": {"_sw": {"lng": -10, "lat": 40}, "_ne": {"lng": 10, "lat": 60}}}})
    assert len(seen) == 4

    # editing the polygon selects by it again; deleting the last one leaves nothing
    # selected, even with an earlier click
    _drawn(m, "p1", "draw_features_updated")
    assert seen[-1] == ("polygons", [1, 2])
    _drawn(m, "p1", "draw_features_deleted")
    assert seen[-1] == (None, [])
    assert m.get_selection("d", "latest").pl().height == 0


def test_latest_needs_a_click_or_polygon_mode():
    m = Map()
    m.add_dynamic_data("d", _points(), selected_by="bounds")
    with pytest.raises(ValueError, match="no click or polygon"):
        m.get_selection("d", "latest")


def test_marimo_selection_state():
    from mapso.ui.marimo import MarimoMap

    m = MarimoMap()
    m.add_dynamic_data("d", _points(), selected_by=["click", "polygon"])
    m.current_zoom = 10
    selection = m.selection_state("d")
    assert m.selection_state("d") is selection  # one per source and mode
    assert selection().mode is None and selection().data.pl().height == 0
    _click(m, 2.0, 51.0)
    assert selection().mode == "click"
    assert selection().data.pl()["v"].to_list() == [2]
    _drawn(m, "p1")
    assert selection().mode == "polygons"
    assert sorted(selection().data.pl()["v"]) == [1, 2]
