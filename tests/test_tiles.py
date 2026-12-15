"""Vector-tile rendering (add_data(render="mvt")): the tile read (ParquetSource.tile_mvt,
DuckDB's ST_AsMVT) and the Map / widget plumbing that serves tiles over the comm."""

import math

import duckdb
import pytest

from mapso.map import Map
from mapso.map.sources.parquet.tiles import CENTROIDS_LAYER, FEATURES_LAYER, tile_bounds
from mapso.synthetic import clustered_points, grid_polygons, lines, timestamped_points
from mapso.widget import tile_url

WORLD = {"_sw": {"lng": -180, "lat": -85}, "_ne": {"lng": 180, "lat": 85}}


@pytest.fixture(scope="module")
def gdal():
    con = duckdb.connect()
    con.execute("LOAD spatial")
    return con


def decode(gdal, tile: bytes, layer: str, z: int, x: int, y: int, tmp_path) -> list[dict]:
    """Read one MVT layer back with GDAL's MVT driver (an independent decoder)."""
    path = tmp_path / f"t_{z}_{x}_{y}_{layer}.mvt"
    path.write_bytes(tile)
    try:
        rel = gdal.sql(f"SELECT * FROM ST_Read('{path}', layer='{layer}', "
                       f"open_options=['Z={z}', 'X={x}', 'Y={y}'])")
    except duckdb.Error as err:  # GDAL lists no layer that has no features
        if "not found" in str(err).lower() or "layer" in str(err).lower():
            return []
        raise
    return [dict(zip(rel.columns, row, strict=True)) for row in rel.fetchall()]


def _capture(widget):
    sent = []
    widget.send = lambda content, buffers=None: sent.append((content, buffers))
    return sent


def _tile_request(m, z, x, y, source="pts"):
    sent = _capture(m.m)
    m.m._on_frontend_msg(m.m, {"type": "tile", "id": "v:1", "source": f"{source}_tiles",
                               "z": z, "x": x, "y": y}, [])
    (reply, buffers), = sent
    assert reply["type"] == "tile" and reply["id"] == "v:1"
    return reply, buffers


# ---- the tile grid ------------------------------------------------------------------------

def test_tile_bounds_are_web_mercator():
    assert tile_bounds(0, 0, 0) == pytest.approx((-180, -85.0511, 180, 85.0511), abs=1e-4)
    west, south, east, north = tile_bounds(1, 1, 0)
    assert (west, south, east) == pytest.approx((0, 0, 180))
    assert north == pytest.approx(85.0511, abs=1e-4)
    # neighbours share their edges exactly
    assert tile_bounds(5, 3, 7)[2] == tile_bounds(5, 4, 7)[0]
    assert tile_bounds(5, 3, 7)[1] == tile_bounds(5, 3, 8)[3]
    assert math.isclose(tile_bounds(3, 4, 4)[3], 0.0, abs_tol=1e-12)


# ---- the tile read ------------------------------------------------------------------------

def test_tile_conserves_features_and_carries_both_layers(gdal, tmp_path):
    m = Map()
    m.add_data("pts", clustered_points(20_000), render="mvt")
    src = m.sources["pts"]
    tile = src.tile_mvt(0, 0, 0)
    features = decode(gdal, tile, FEATURES_LAYER, 0, 0, 0, tmp_path)
    centroids = decode(gdal, tile, CENTROIDS_LAYER, 0, 0, 0, tmp_path)
    assert features and len(features) == len(centroids)
    # every input point is counted once, whether aggregated or not
    assert sum(f["n_geoms_aggregated"] for f in features) == 20_000
    # render bookkeeping stays out of the properties; geom_type stays (layer filters use it)
    assert "centroid_lng" not in features[0] and "geom_family" not in features[0]
    assert features[0]["geom_type"] == "POINT"


def test_empty_tile_is_a_valid_empty_mvt(gdal, tmp_path):
    m = Map()
    m.add_data("poly", grid_polygons(), render="mvt")  # within lon -100..100, lat -40..40
    z, x, y = 6, 0, 0  # the far north-west corner of the world
    tile = m.sources["poly"].tile_mvt(z, x, y)
    assert isinstance(tile, bytes)
    assert decode(gdal, tile, FEATURES_LAYER, z, x, y, tmp_path) == []


def test_a_feature_geos_cannot_encode_does_not_blank_the_tile(gdal, tmp_path):
    # snapping this (valid) polygon to the tile grid makes GEOS throw inside ST_AsMVTGeom;
    # that used to fail the WHOLE tile, which the widget draws as an empty square
    from pathlib import Path

    import polars as pl

    from mapso.simplification import NoSimplification

    lines_ = [ln for ln in (Path(__file__).parent / "fixtures" / "mvt_topology_polygon.wkt")
              .read_text().splitlines() if ln and not ln.startswith("#")]
    z, x, y = (int(v) for v in lines_[0].split())
    west, south, east, north = tile_bounds(z, x, y)
    cx, cy = (west + east) / 2, (south + north) / 2
    square = (f"POLYGON(({cx} {cy}, {cx + 0.1} {cy}, {cx + 0.1} {cy + 0.1}, "
              f"{cx} {cy + 0.1}, {cx} {cy}))")
    df = pl.DataFrame({"geom": [lines_[1], square], "kind": ["awkward", "plain"]})
    m = Map()
    m.add_data("poly", df, render="mvt", simplification=NoSimplification())
    tile = m.sources["poly"].tile_mvt(z, x, y)
    kinds = {f["kind"] for f in decode(gdal, tile, FEATURES_LAYER, z, x, y, tmp_path)}
    assert "plain" in kinds  # the rest of the tile still renders
    assert "awkward" in kinds  # and the awkward one is recovered by its made-valid retry


def test_a_zero_length_line_does_not_blank_the_tile(gdal, tmp_path):
    # a line whose points all coincide (a vessel's two identical AIS positions) has an
    # empty centroid, stored as NULL; DuckDB spatial's ST_AsMVTGeom misreads a NULL that
    # shares a vector with real geometries, which used to fail the whole tile
    import polars as pl

    from mapso.simplification import NoSimplification

    wkt = [f"LINESTRING({i} {i}, {i + 1} {i + 0.5})" for i in range(5)]
    wkt.insert(2, "LINESTRING(2.5 2.5, 2.5 2.5)")
    df = pl.DataFrame({"geom": wkt, "kind": ["line"] * 2 + ["stuck"] + ["line"] * 3})
    m = Map()
    m.add_data("tracks", df, render="mvt", simplification=NoSimplification())
    z, x, y = 3, 4, 3  # 0..10 E, 0..41 N: every line
    tile = m.sources["tracks"].tile_mvt(z, x, y)
    assert {f["kind"] for f in decode(gdal, tile, FEATURES_LAYER, z, x, y, tmp_path)} >= {"line"}
    assert len(decode(gdal, tile, CENTROIDS_LAYER, z, x, y, tmp_path)) == 5


@pytest.mark.parametrize("storage", ["geoparquet", "parquet"])
def test_tiles_from_both_storage_encodings(gdal, tmp_path, storage):
    m = Map()
    m.add_data("lines", lines(), storage=storage, render="mvt")
    features = decode(gdal, m.sources["lines"].tile_mvt(0, 0, 0), FEATURES_LAYER, 0, 0, 0, tmp_path)
    assert features and {f["geom_type"] for f in features} <= {"LINESTRING", "MULTILINESTRING"}


def test_property_types_the_encoder_lacks_are_cast(gdal, tmp_path):
    m = Map()
    m.add_data("ev", timestamped_points(2_000), render="mvt")
    features = decode(gdal, m.sources["ev"].tile_mvt(0, 0, 0), FEATURES_LAYER, 0, 0, 0, tmp_path)
    ts = next(c for c, v in m.sources["ev"].columns.items() if "TIMESTAMP" in str(v.get("data_type")))
    assert isinstance(features[0][ts], str) and features[0][ts][:2] in ("19", "20")


def test_centroids_belong_to_exactly_one_tile(gdal, tmp_path):
    m = Map()
    m.add_data("pts", clustered_points(5_000), render="mvt")
    src = m.sources["pts"]
    total = sum(f["n_geoms_aggregated"]
                for x in range(2) for y in range(2)
                for f in decode(gdal, src.tile_mvt(1, x, y), CENTROIDS_LAYER, 1, x, y, tmp_path))
    assert total == 5_000


# ---- the map and the widget ---------------------------------------------------------------

def test_tiled_source_is_a_shared_vector_source_on_the_widget():
    m = Map(render="mvt")
    m.add_data("pts", clustered_points(2_000))
    m.add_layer("pts", "circle")
    m.add_layer("pts", "heatmap")
    m.show()
    spec = m.m._sources["pts_tiles"]
    assert spec["type"] == "vector" and spec["tiles"] == [tile_url("pts_tiles", 0)]
    layers = m.m._layers
    assert {layers[n]["source"] for n in layers} == {"pts_tiles"}
    assert layers["pts_circle_layer"]["source-layer"] == CENTROIDS_LAYER
    # no GeoJSON copy of the data lives anywhere on the widget
    assert not any("data" in s for s in m.m._sources.values())


def test_vector_tiles_are_the_default_and_add_data_overrides_it():
    m = Map()
    assert m.render == "mvt"
    m.add_data("a", clustered_points(500))
    m.add_data("b", clustered_points(500), render="geojson")
    assert m._is_tiled("a") and not m._is_tiled("b")
    assert not Map(render="geojson").render == "mvt"
    with pytest.raises(ValueError, match="render"):
        m.add_data("c", clustered_points(500), render="pbf")


def test_widget_answers_a_tile_request_with_binary_mvt(gdal, tmp_path):
    m = Map(render="mvt")
    m.add_data("pts", clustered_points(2_000))
    m.add_layer("pts", "circle")
    m.show()
    reply, buffers = _tile_request(m, 0, 0, 0)
    assert "error" not in reply
    features = decode(gdal, bytes(buffers[0]), FEATURES_LAYER, 0, 0, 0, tmp_path)
    assert sum(f["n_geoms_aggregated"] for f in features) == 2_000


def test_a_bad_tile_request_answers_with_an_error():
    m = Map(render="mvt")
    m.add_data("pts", clustered_points(500))
    m.show()
    reply, buffers = _tile_request(m, 0, 0, 0, source="nope")
    assert "error" in reply and buffers is None


def test_view_changes_push_no_data_for_a_tiled_source():
    m = Map(render="mvt")
    m.add_data("pts", clustered_points(2_000), selected_by="bounds")
    m.add_layer("pts", "circle")
    m.show()
    sent = _capture(m.m)
    for zoom in (0, 3, 7):
        m._handle_update({"type": "change", "name": "view_state", "new": {"zoom": zoom, "bounds": WORLD}})
        WORLD["_sw"]["lng"] += 1  # a new viewport each time
    assert not [c for c, _ in sent if c.get("op") == "setData"]
    assert m.last_source_update["pts"]["regime"] == "tiles"
    # the bounds selection still follows the viewport
    assert m.get_data_in_bounds("pts").count("*").fetchone()[0] > 0


def test_server_side_filter_change_refetches_tiles(gdal, tmp_path):
    m = Map(render="mvt")
    m.add_data("pts", clustered_points(4_000))
    m.add_layer("pts", "circle")
    f = m.add_filter("pts", "category", filter_type="multiselect")
    m.show()
    _, before = _tile_request(m, 0, 0, 0)

    sent = _capture(m.m)
    m._update_filter_property("pts", f.name, {"selected": [f.selected[0]]})
    set_tiles = [c for c, _ in sent if c.get("op") == "setTiles"]
    assert set_tiles and set_tiles[-1]["args"] == ["pts_tiles", [tile_url("pts_tiles", 1)]]
    assert m.m._sources["pts_tiles"]["tiles"] == [tile_url("pts_tiles", 1)]  # a late view too

    _, after = _tile_request(m, 0, 0, 0)
    n = lambda tile: sum(r["n_geoms_aggregated"]  # noqa: E731
                         for r in decode(gdal, bytes(tile[0]), FEATURES_LAYER, 0, 0, 0, tmp_path))
    assert 0 < n(after) < n(before) == 4_000


def test_tiles_are_cached_per_version():
    m = Map(render="mvt")
    m.add_data("pts", clustered_points(1_000))
    m.show()
    calls = []
    tile_mvt = m.sources["pts"].tile_mvt
    m.sources["pts"].tile_mvt = lambda *a, **k: calls.append(a) or tile_mvt(*a, **k)
    _tile_request(m, 1, 0, 0)
    _tile_request(m, 1, 0, 0)  # a second view asking for the same tile
    assert len(calls) == 1
    m._invalidate_tiles("pts")
    _tile_request(m, 1, 0, 0)
    assert len(calls) == 2


# ---- time buckets are shown as buckets ---------------------------------------------------

QUAKES = "data/california_earthquakes.parquet"  # 1990-2026: DateTime bucketed by year


def _quakes(render):
    from pathlib import Path

    m = Map(render=render)
    m.add_data("q", str(Path(__file__).resolve().parents[1] / QUAKES))
    assert m.sources["q"].layout.time_bucket == {"DateTime": "year"}
    return m


def test_geojson_shows_a_time_bucket_as_its_label():
    # an aggregated bin holds the bucket's START: as a timestamp ("2026-01-01 00:00:00") a
    # tooltip showed a precise time no quake in the bin has. It is shown as the bucket.
    m = _quakes("geojson")
    years = {f["properties"]["DateTime"] for f in m.sources["q"].data_geojson["features"]}
    assert years and all(len(y) == 4 and y.isdigit() for y in years)
    # full resolution keeps real timestamps
    raw = m.sources["q"].get_data(10 ** 9, "POLYGON ((-125 32, -114 32, -114 42, -125 42, -125 32))",
                                  labels=True).limit(1).pl()
    assert raw["DateTime"].dtype.is_temporal()


def test_selections_keep_real_timestamps():
    # the render relation behind get_data_in_bounds reads the same aggregated tile, but it
    # is data: its timestamps stay timestamps (the label is for display only)
    from pathlib import Path

    m = Map(render="geojson")
    m.add_data("q", str(Path(__file__).resolve().parents[1] / QUAKES), selected_by=["bounds"])
    m.add_circle_layer("q")
    m.show()
    m._handle_update({"type": "change", "name": "view_state", "new": {
        "zoom": 2, "center": {"lng": -119, "lat": 37},
        "bounds": {"_sw": {"lng": -130, "lat": 30}, "_ne": {"lng": -110, "lat": 44}}}})
    shown = {f["properties"]["DateTime"] for f in m.m._sources["q_circle_layer"]["data"]["features"]}
    assert shown and all(len(y) == 4 for y in shown)  # what the browser draws: labels
    assert m.get_data_in_bounds("q", full_resolution=False).limit(1).pl()["DateTime"].dtype.is_temporal()


def test_tiles_show_a_time_bucket_as_its_label(gdal, tmp_path):
    m = _quakes("mvt")
    features = decode(gdal, m.sources["q"].tile_mvt(0, 0, 0), FEATURES_LAYER, 0, 0, 0, tmp_path)
    assert features and all(len(f["DateTime"]) == 4 for f in features)


def test_a_tile_set_shows_a_time_bucket_as_its_label(tmp_path):
    from pathlib import Path

    builder = Map(render="geojson")
    builder.add_data("q", str(Path(__file__).resolve().parents[1] / QUAKES))
    out = builder.export_tiles("q", tmp_path / "q")
    m = Map(render="geojson")
    m.add_tiles("q", str(out))
    years = {f["properties"]["DateTime"] for f in m.sources["q"].data_geojson["features"]}
    assert years and all(len(y) == 4 for y in years)
