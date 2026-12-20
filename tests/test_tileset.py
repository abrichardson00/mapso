"""Tile sets: a built pyramid exported and read back without the data or spatial."""

import json
import math
import os
from pathlib import Path

import pytest

from mapso.map import Map
from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT
from mapso.synthetic import clustered_points, grid_polygons, timestamped_points, uniform_points
from range_server import RangeServer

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
    m = Map()
    assert not spatial_loaded(m)
    m.add_tiles("pts", out, selected_by="bounds", render="geojson")
    m.add_layer("pts", "circle")
    f = m.add_filter("pts", "category", filter_type="multiselect")
    m.show()

    src = m.sources["pts"]
    assert sum(feat["properties"]["n_geoms_aggregated"] for feat in src.data_geojson["features"]) == 20_000
    assert src.data_geojson["features"][0]["geometry"]["type"] == "Point"
    assert len(src.columns["category"]["distinct_values"]) == 4  # stats rescanned from the parquet

    for zoom, bounds in [(2, WORLD), (5, EUROPE), (12, EUROPE)]:
        m._handle_update({"type": "change", "name": "view_state", "new": {"zoom": zoom, "bounds": bounds}})
    m._update_filter_property("pts", f.name, {"selected": [f.selected[0]]})
    in_bounds = m.get_data_in_bounds("pts", full_resolution=False).pl()
    assert set(in_bounds["category"]) <= {f.selected[0]}
    assert "geometry" in in_bounds.columns
    assert not spatial_loaded(m)


@pytest.mark.parametrize("zoom", [0, 3, 6, 10 ** 9])
def test_counts_match_the_source_it_came_from(tmp_path, zoom):
    builder, out = _export(tmp_path, clustered_points(20_000), render="geojson")
    viewer = Map(render="geojson")
    viewer.add_tiles("pts", out)
    a = builder.sources["pts"].get_data(zoom, GLOBAL_MAP_BOUNDS_WKT)
    b = viewer.sources["pts"].get_data(zoom, GLOBAL_MAP_BOUNDS_WKT)
    assert _n(a) == _n(b) == 20_000


def test_feature_count_is_the_same_for_a_source_and_its_tile_set(tmp_path):
    builder, out = _export(tmp_path, clustered_points(5_000), render="geojson")
    viewer = Map(render="geojson")
    viewer.add_tiles("pts", out)
    assert builder.feature_count("pts") == viewer.feature_count("pts") == 5_000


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
    controls = m.controls("ev")
    m._handle_update({"type": "change", "name": "view_state", "new": {"zoom": 3, "bounds": EUROPE}})
    assert controls and all(c is not None for c in controls.values())
    assert not spatial_loaded(m)


def _httpfs_available() -> bool:
    import duckdb

    try:
        duckdb.connect().execute("INSTALL httpfs; LOAD httpfs")
        return True
    except duckdb.Error:
        return False


# a viewport holding a small part of 60k uniform points: full.parquet (6 row groups)
SMALL_VIEW = "POLYGON ((0 0, 20 0, 20 15, 0 15, 0 0))"


def _viewport_count(source) -> int:
    return _n(source.get_data(10 ** 9, SMALL_VIEW))


@pytest.mark.skipif(not _httpfs_available(), reason="httpfs can't be installed (offline?)")
def test_a_url_tile_set_range_reads_through_httpfs(tmp_path):
    _, out = _export(tmp_path, uniform_points(60_000))
    local = Map(render="geojson")
    local.add_tiles("pts", out)
    with RangeServer(tmp_path) as srv:
        m = Map(render="geojson")
        m.add_tiles("pts", f"{srv.url}/pts/")
        src = m.sources["pts"]
        assert src._remote_mode == "httpfs"
        assert _n(src.get_data(0, GLOBAL_MAP_BOUNDS_WKT)) == 60_000
        srv.clear()
        assert _viewport_count(src) == _viewport_count(local.sources["pts"]) > 0
        full = (Path(out) / "full.parquet").stat().st_size
        assert 0 < srv.sent()["/pts/full.parquet"] < full / 2  # the footer + a row group or two
        assert not spatial_loaded(m)


def test_a_url_tile_set_downloads_when_httpfs_is_unavailable(tmp_path, monkeypatch):
    import mapso.map.remote as remote

    def offline(con, path):
        raise RuntimeError("no network to install httpfs")

    monkeypatch.setattr(remote, "ensure_remote_extension", offline)
    _, out = _export(tmp_path, clustered_points(5_000))
    with RangeServer(tmp_path, ranges=False) as srv:
        m = Map(render="geojson")
        m.add_tiles("pts", f"{srv.url}/pts/")
        assert m.sources["pts"]._remote_mode == "download"
        assert _n(m.sources["pts"].get_data(10 ** 9, GLOBAL_MAP_BOUNDS_WKT)) == 5_000
        assert _n(m.sources["pts"].get_data(10 ** 9, GLOBAL_MAP_BOUNDS_WKT)) == 5_000
        assert srv.sent()["/pts/full.parquet"] == (Path(out) / "full.parquet").stat().st_size  # once


def test_a_url_tile_set_from_a_server_without_range_support(tmp_path):
    _, out = _export(tmp_path, clustered_points(5_000))
    with RangeServer(tmp_path, ranges=False) as srv:
        m = Map(render="geojson")
        m.add_tiles("pts", f"{srv.url}/pts/")
        assert _n(m.sources["pts"].get_data(10 ** 9, GLOBAL_MAP_BOUNDS_WKT)) == 5_000


# ---- the range filesystem Pyodide uses (over urllib here) ----

def test_the_range_filesystem_reads_exact_bytes_and_caches_blocks(tmp_path):
    pytest.importorskip("fsspec")
    from mapso.map.range_fs import RangeFileSystem, range_url, urllib_transport

    blob = os.urandom(300_000)
    (tmp_path / "blob.bin").write_bytes(blob)
    for ranges in (True, False):
        with RangeServer(tmp_path, ranges=ranges) as srv:
            fs = RangeFileSystem(urllib_transport, block_size=64 * 1024)
            url = range_url(f"{srv.url}/blob.bin")
            assert fs.info(url)["size"] == len(blob)
            with fs.open(url) as f:
                f.seek(100_000)
                assert f.read(70_000) == blob[100_000:170_000]
                f.seek(len(blob) - 10)
                assert f.read() == blob[-10:]
            requests = fs.stats["requests"]
            with fs.open(url) as f:  # a new open (as DuckDB does per query): cached
                f.seek(120_000)
                assert f.read(10) == blob[120_000:120_010]
            assert fs.stats["requests"] == requests
            if ranges:
                assert srv.sent()["/blob.bin"] < len(blob)


def test_a_url_tile_set_range_reads_through_the_range_filesystem(tmp_path, monkeypatch):
    pytest.importorskip("fsspec")
    from mapso.map.range_fs import register_range_fs, urllib_transport
    from mapso.map.sources.tileset import TileSetSource

    def range_mode(self):
        self._range_fs = register_range_fs(self.con, urllib_transport)
        return "range"

    monkeypatch.setattr(TileSetSource, "_choose_remote_mode", range_mode)
    _, out = _export(tmp_path, uniform_points(60_000))
    local = Map(render="geojson")
    local.add_tiles("pts", out)
    with RangeServer(tmp_path) as srv:
        m = Map(render="geojson")
        m.add_tiles("pts", f"{srv.url}/pts/")
        src = m.sources["pts"]
        assert src._remote_mode == "range"
        srv.clear()
        assert _viewport_count(src) == _viewport_count(local.sources["pts"]) > 0
        assert 0 < srv.sent()["/pts/full.parquet"] < (Path(out) / "full.parquet").stat().st_size / 2
        srv.clear()
        _viewport_count(src)  # again: served from the block cache
        assert srv.sent().get("/pts/full.parquet", 0) == 0


def test_tiles_are_hilbert_ordered_so_row_groups_are_compact(tmp_path):
    import duckdb

    builder, out = _export(tmp_path, uniform_points(100_000))
    groups = duckdb.sql(f"""
        SELECT row_group_id,
               min(stats_min_value::DOUBLE) FILTER (path_in_schema = 'xmin') AS x0,
               max(stats_max_value::DOUBLE) FILTER (path_in_schema = 'xmax') AS x1,
               min(stats_min_value::DOUBLE) FILTER (path_in_schema = 'ymin') AS y0,
               max(stats_max_value::DOUBLE) FILTER (path_in_schema = 'ymax') AS y1
        FROM (SELECT * FROM parquet_metadata('{Path(out) / "full.parquet"}')
              WHERE path_in_schema IN ('xmin', 'xmax', 'ymin', 'ymax'))
        GROUP BY row_group_id
    """).fetchall()
    assert len(groups) >= 8
    full_width = sum(1 for _, x0, x1, _, _ in groups if x1 - x0 > 0.9 * 360)
    assert full_width <= len(groups) // 4
    w, s, e, n = 0, 0, 20, 15
    hit = sum(1 for _, x0, x1, y0, y1 in groups if x0 <= e and x1 >= w and y0 <= n and y1 >= s)
    assert hit <= 3


def test_a_tile_set_can_still_be_vector_tiles_where_spatial_exists(tmp_path):
    _, out = _export(tmp_path, clustered_points(5_000))
    m = Map()
    m.add_tiles("pts", out)
    m.show()
    assert m._is_tiled("pts")
    assert len(m._serve_tile("pts_tiles", 0, 0, 0)) > 0


QUAKES = Path(__file__).resolve().parents[1] / "data" / "california_earthquakes.parquet"
LA = "POLYGON ((-119 33.5, -117 33.5, -117 34.6, -119 34.6, -119 33.5))"


def _draw(m, wkt):
    import shapely

    geometry = json.loads(shapely.to_geojson(shapely.from_wkt(wkt)))
    m._handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": geometry}]})


def test_polygon_and_click_selections_match_the_source_without_spatial(tmp_path):
    # spatial's ST_* on the built source and shapely on the tile set return the same rows
    builder, out = _export(tmp_path, str(QUAKES), name="quakes",
                           selected_by=["bounds", "polygon", "click"], render="geojson")
    tiles = Map()
    tiles.add_tiles("quakes", out, selected_by=["bounds", "polygon", "click"], render="geojson")
    first = tiles.duckdb_con.sql(f"SELECT Longitude, Latitude FROM read_parquet('{QUAKES}') "
                                 "ORDER BY Magnitude DESC LIMIT 1").fetchone()
    for m in (builder, tiles):
        m.add_layer("quakes", "circle")
        m.show()
        m._handle_update({"type": "change", "name": "view_state", "new": {"zoom": 7, "bounds": {
            "_sw": {"lng": -125, "lat": 32}, "_ne": {"lng": -114, "lat": 42}}}})
        _draw(m, LA)

    def ids(rel):
        return sorted(rel.pl()["EventID"].to_list())

    exact = builder._get_data_in_polygon("quakes", "p1")
    assert len(ids(exact)) > 100
    assert ids(tiles._get_data_in_polygon("quakes", "p1")) == ids(exact)
    tile_sel = tiles._get_data_in_polygon("quakes", "p1").pl()
    assert set(tile_sel.columns) == set(exact.pl().columns)
    assert str(tile_sel["geom"][0]).startswith("POINT") and str(tile_sel["centroid"][0]).startswith("POINT")
    assert (_n(tiles._get_data_in_polygon("quakes", "p1", full_resolution=False))
            == _n(builder._get_data_in_polygon("quakes", "p1", full_resolution=False)))

    for m in (builder, tiles):
        _click(m, *first)
    native_click = builder.get_clicked_data("quakes").pl()
    tile_click = tiles.get_clicked_data("quakes").pl()
    assert len(native_click) >= 1
    # nearest first; ties come in any order

    def by_distance(df):
        return [(round(math.hypot(lng - first[0], lat - first[1]), 9), eid)
                for lng, lat, eid in df.select("Longitude", "Latitude", "EventID").iter_rows()]

    assert sorted(by_distance(tile_click)) == sorted(by_distance(native_click))
    for df in (tile_click, native_click):
        distances = [d for d, _ in by_distance(df)]
        assert distances == sorted(distances)
    assert not spatial_loaded(tiles)


def _click(m, lng, lat):
    m._handle_update({"type": "change", "name": "clicked", "new": {"lng": lng, "lat": lat}})


def test_what_a_tile_set_cannot_do(tmp_path):
    with pytest.raises(ValueError, match="not a mapso tile set"):
        (tmp_path / "bad").mkdir()
        (tmp_path / "bad" / "tileset.json").write_text("{}")
        Map().add_tiles("bad", tmp_path / "bad")
    part = Map()
    part.add_data("p", clustered_points(1_000), partitions=["category"])
    with pytest.raises(NotImplementedError):
        part.export_tiles("p", tmp_path / "p")


def test_a_tile_set_map_imports_neither_polars_nor_matplotlib(tmp_path):
    # in Pyodide each costs hundreds of MB of tab memory (polars ~330, matplotlib ~70)
    import subprocess
    import sys

    _, out = _export(tmp_path, timestamped_points(n=2_000))
    code = f"""
import sys
from mapso.map import Map
m = Map()
m.add_tiles("pts", {str(out)!r}, selected_by=["bounds", "click"], render="geojson")
m.add_circle_layer("pts", color_by="category", size_by="value")
m.add_heatmap_layer("pts", name="heat", colormap=["#00796b", "orange"])
m.add_filter("pts", "category", filter_type="multiselect")
m.add_filter("pts", "ts")
m.controls()
m.show()
m._handle_update({{"type": "change", "name": "view_state",
                  "new": {{"zoom": 5, "bounds": {EUROPE!r}}}}})
heavy = sorted({{name.split(".")[0] for name in sys.modules}} & {{"polars", "matplotlib"}})
print(",".join(heavy))
"""
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "", result.stdout
