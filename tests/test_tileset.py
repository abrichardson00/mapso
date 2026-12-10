"""Tile sets (Map.export_tiles / Map.add_tiles): a built pyramid read back by a map that has
neither the original data nor DuckDB's spatial extension - what makes WASM possible."""

import functools
import http.server
import json
import threading
from pathlib import Path

import pytest

from mapso.map import Map
from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT
from mapso.synthetic import clustered_points, grid_polygons, timestamped_points

WORLD = {"_sw": {"lng": -180, "lat": -85}, "_ne": {"lng": 180, "lat": 85}}
EUROPE = {"_sw": {"lng": -10, "lat": 35}, "_ne": {"lng": 30, "lat": 60}}


def spatial_loaded(m: Map) -> bool:
    return m.duckdb_con.execute(
        "SELECT loaded FROM duckdb_extensions() WHERE extension_name = 'spatial'"
    ).fetchone()[0]


def _export(tmp_path, df, name="pts", **kwargs):
    builder = Map()
    builder.add_data(name, df, **kwargs)
    return builder, builder.export_tiles(name, tmp_path / name)


def _n(relation) -> int:
    return int(relation.aggregate("sum(n_geoms_aggregated)").fetchone()[0] or 0)


def test_export_writes_files_and_a_relative_manifest(tmp_path):
    builder, out = _export(tmp_path, clustered_points(5_000))
    manifest = json.loads((tmp_path / "pts" / "tileset.json").read_text())
    assert manifest["format"] == "mapso-tileset" and manifest["storage"] == "geoparquet"
    files = manifest["layout"]["parquet_files"]
    assert files["full"] == "full.parquet"
    assert all((tmp_path / "pts" / f).is_file() for f in files.values())
    assert manifest["layout"]["zoom_levels"] == builder.sources["pts"].layout.zoom_levels


def test_a_tile_set_renders_filters_and_selects_without_spatial(tmp_path):
    _, out = _export(tmp_path, clustered_points(20_000))
    m = Map()  # the default render (mvt) falls back to nothing: add_tiles says geojson below
    assert not spatial_loaded(m)  # a Map no longer loads spatial up front
    m.add_tiles("pts", out, selected_by="bounds", render="geojson")
    m.add_layer("pts", "circle")
    f = m.add_filter("pts", "category", filter_type="multiselect")
    m.show()

    src = m.sources["pts"]
    assert sum(feat["properties"]["n_geoms_aggregated"] for feat in src.data_geojson["features"]) == 20_000
    assert src.data_geojson["features"][0]["geometry"]["type"] == "Point"
    assert len(src.columns["category"]["distinct_values"]) == 4  # stats rescanned from the parquet

    for zoom, bounds in [(2, WORLD), (5, EUROPE), (12, EUROPE)]:
        m.handle_update({"type": "change", "name": "view_state", "new": {"zoom": zoom, "bounds": bounds}})
    m._update_filter_property("pts", f.name, {"selected": [f.selected[0]]})
    in_bounds = m.get_data_in_bounds("pts").pl()
    assert set(in_bounds["category"]) <= {f.selected[0]}
    assert "geometry" in in_bounds.columns
    assert not spatial_loaded(m)  # ... and still never loaded


@pytest.mark.parametrize("zoom", [0, 3, 6, 10 ** 9])
def test_counts_match_the_source_it_came_from(tmp_path, zoom):
    builder, out = _export(tmp_path, clustered_points(20_000), render="geojson")
    viewer = Map(render="geojson")
    viewer.add_tiles("pts", out)
    a = builder.sources["pts"].get_data(zoom, GLOBAL_MAP_BOUNDS_WKT)
    b = viewer.sources["pts"].get_data(zoom, GLOBAL_MAP_BOUNDS_WKT)
    assert _n(a) == _n(b) == 20_000


def test_geojson_text_storage_and_time_columns(tmp_path):
    _, out = _export(tmp_path, grid_polygons(), name="poly", storage="parquet")
    m = Map(render="geojson")
    m.add_tiles("poly", out)
    feature = m.sources["poly"].data_geojson["features"][0]
    assert feature["geometry"]["type"] == "Polygon"

    _, out = _export(tmp_path, timestamped_points(3_000), name="ev")
    m.add_tiles("ev", out)
    ts = next(c for c, v in m.sources["ev"].columns.items() if "TIMESTAMP" in str(v.get("data_type")))
    m.add_filter("ev", ts, filter_type="range")
    m.show()
    controls = m.controls("ev")  # synced controls + crossfilter counts read plain SQL too
    m.handle_update({"type": "change", "name": "view_state", "new": {"zoom": 3, "bounds": EUROPE}})
    assert controls and all(c is not None for c in controls.values())
    assert not spatial_loaded(m)


def test_a_tile_set_from_a_url_downloads_files_on_first_use(tmp_path):
    _, out = _export(tmp_path, clustered_points(5_000))
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *a, **k: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        m = Map(render="geojson")
        m.add_tiles("pts", f"http://127.0.0.1:{server.server_address[1]}/pts/")
        assert _n(m.sources["pts"].get_data(10 ** 9, GLOBAL_MAP_BOUNDS_WKT)) == 5_000
    finally:
        server.shutdown()


def test_a_tile_set_can_still_be_vector_tiles_where_spatial_exists(tmp_path):
    _, out = _export(tmp_path, clustered_points(5_000))
    m = Map()  # render="mvt" by default
    m.add_tiles("pts", out)
    m.show()
    assert m.is_tiled("pts")
    assert len(m._serve_tile("pts_tiles", 0, 0, 0)) > 0


QUAKES = Path(__file__).resolve().parents[1] / "data" / "california_earthquakes.parquet"
LA = "POLYGON ((-119 33.5, -117 33.5, -117 34.6, -119 34.6, -119 33.5))"


def _draw(m, wkt):
    import shapely

    geometry = json.loads(shapely.to_geojson(shapely.from_wkt(wkt)))
    m.handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": geometry}]})


def test_polygon_and_click_selections_match_the_source_without_spatial(tmp_path):
    # the same selections on the built source (spatial's ST_*) and on its tile set
    # (shapely, spatial never loaded) - what gives a WASM map polygon and click selections
    builder, out = _export(tmp_path, str(QUAKES), name="quakes",
                           selected_by=["bounds", "polygon", "click"], render="geojson")
    tiles = Map()
    tiles.add_tiles("quakes", out, selected_by=["bounds", "polygon", "click"], render="geojson")
    first = tiles.duckdb_con.sql(f"SELECT Longitude, Latitude FROM read_parquet('{QUAKES}') "
                                 "ORDER BY Magnitude DESC LIMIT 1").fetchone()
    for m in (builder, tiles):
        m.add_layer("quakes", "circle")
        m.show()
        m.handle_update({"type": "change", "name": "view_state", "new": {"zoom": 7, "bounds": {
            "_sw": {"lng": -125, "lat": 32}, "_ne": {"lng": -114, "lat": 42}}}})
        _draw(m, LA)

    def ids(rel):
        return sorted(rel.pl()["EventID"].to_list())

    exact = builder.get_data_in_polygon("quakes", "p1")
    assert len(ids(exact)) > 100
    assert ids(tiles.get_data_in_polygon("quakes", "p1")) == ids(exact)
    tile_sel = tiles.get_data_in_polygon("quakes", "p1").pl()
    assert set(tile_sel.columns) == set(exact.pl().columns)
    assert str(tile_sel["geom"][0]).startswith("POINT") and str(tile_sel["centroid"][0]).startswith("POINT")
    # the current-zoom approximation reads the same stored tile on both
    assert (_n(tiles.get_data_in_polygon("quakes", "p1", full_resolution=False))
            == _n(builder.get_data_in_polygon("quakes", "p1", full_resolution=False)))

    for m in (builder, tiles):
        _click(m, *first)
    native_click = builder.get_clicked_data("quakes").pl()
    tile_click = tiles.get_clicked_data("quakes").pl()
    assert len(native_click) >= 1
    assert tile_click["EventID"].to_list() == native_click["EventID"].to_list()  # nearest first
    assert not spatial_loaded(tiles)


def _click(m, lng, lat):
    m.handle_update({"type": "change", "name": "clicked", "new": {"lng": lng, "lat": lat}})


def test_what_a_tile_set_cannot_do(tmp_path):
    with pytest.raises(ValueError, match="not a mapso tile set"):
        (tmp_path / "bad").mkdir()
        (tmp_path / "bad" / "tileset.json").write_text("{}")
        Map().add_tiles("bad", tmp_path / "bad")
    part = Map()
    part.add_data("p", clustered_points(1_000), partitions=["category"])
    with pytest.raises(NotImplementedError):
        part.export_tiles("p", tmp_path / "p")
