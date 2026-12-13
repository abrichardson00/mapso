"""Static export (mapso/map/static_export.py): a source's vector tiles as one PMTiles file
(Map.export_pmtiles), and a plain MapLibre page showing it (Map.export_html). The tiles
are read back with the pmtiles package's reader and decoded with GDAL's MVT driver (an
independent decoder). The page itself is checked in a browser by
scripts/check_static_embed.py."""

import gzip
import json
import re

import duckdb
import pytest

from mapso.map import Map
from mapso.map.sources.parquet.tiles import CENTROIDS_LAYER, FEATURES_LAYER
from mapso.map.static_export import default_max_zoom
from mapso.synthetic import clustered_points, grid_polygons

pmtiles = pytest.importorskip("pmtiles")
from pmtiles.reader import MmapSource, Reader, all_tiles  # noqa: E402
from pmtiles.tile import Compression, TileType  # noqa: E402

N_POINTS = 3_000


@pytest.fixture(scope="module")
def gdal():
    con = duckdb.connect()
    con.execute("LOAD spatial")
    return con


def decode(gdal, tile: bytes, layer: str, z: int, x: int, y: int, tmp_path) -> list[dict]:
    path = tmp_path / f"t_{z}_{x}_{y}_{layer}.mvt"
    path.write_bytes(tile)
    try:
        rel = gdal.sql(f"SELECT * FROM ST_Read('{path}', layer='{layer}', "
                       f"open_options=['Z={z}', 'X={x}', 'Y={y}'])")
    except duckdb.Error as err:  # GDAL lists no layer that has no features
        if "layer" in str(err).lower():
            return []
        raise
    # OGC_FID / mvt_id are GDAL's (a row number, the absent feature id), not tile properties
    return [{k: v for k, v in zip(rel.columns, row, strict=True) if k not in ("OGC_FID", "mvt_id")}
            for row in rel.fetchall()]


def read_archive(path):
    """(header, metadata, {(z, x, y): mvt bytes})"""
    with open(path, "rb") as f:
        get = MmapSource(f)
        reader = Reader(get)
        header, metadata = reader.header(), reader.metadata()
        tiles = {zxy: gzip.decompress(data) for zxy, data in all_tiles(get)}
    return header, metadata, tiles


@pytest.fixture(scope="module")
def points_map():
    m = Map(render="mvt")
    m.add_data("pts", clustered_points(N_POINTS, clusters=4, spread=1.0, bbox=(-20, -20, 20, 20)))
    m.add_layer("pts", "circle", properties={"color": {"value": "Hokusai1", "by": "category"}})
    return m


def test_export_pmtiles_writes_every_occupied_tile(points_map, gdal, tmp_path):
    source = points_map.sources["pts"]
    summary = points_map.export_pmtiles("pts", tmp_path / "pts.pmtiles")
    header, metadata, tiles = read_archive(tmp_path / "pts.pmtiles")

    # default zoom range: 0 .. one past the pyramid's top (the first full-resolution zoom)
    top = source.layout.max_zoom_simplified
    assert default_max_zoom(source) == top + 1
    assert (header["min_zoom"], header["max_zoom"]) == (0, top + 1)
    assert header["tile_type"] == TileType.MVT and header["tile_compression"] == Compression.GZIP
    assert summary["tiles"] == len(tiles) == header["addressed_tiles_count"]
    assert {z for z, _, _ in tiles} == set(range(top + 2))
    assert len([t for t in tiles if t[0] == 0]) == 1

    # bounds and center in the header and the TileJSON-style metadata
    west, south, east, north = metadata["bounds"]
    assert -30 < west < east < 30 and -30 < south < north < 30
    assert header["min_lon_e7"] == round(west * 1e7) and header["max_lat_e7"] == round(north * 1e7)
    assert metadata["minzoom"] == 0 and metadata["maxzoom"] == top + 1
    layers = {layer["id"]: layer for layer in metadata["vector_layers"]}
    assert set(layers) == {FEATURES_LAYER, CENTROIDS_LAYER}
    fields = layers[CENTROIDS_LAYER]["fields"]
    assert fields["category"] == "String" and fields["value"] == "Number"
    assert fields["n_geoms_aggregated"] == "Number"
    assert metadata["mapso"]["filtered"] is True and metadata["mapso"]["filters"] == []

    # the tiles are the live map's tiles (same features; their order within a tile may differ)
    def rows(mvt, z, x, y):
        return sorted(sorted((k, str(v)) for k, v in r.items())
                      for r in decode(gdal, mvt, CENTROIDS_LAYER, z, x, y, tmp_path))
    for (z, x, y), mvt in list(tiles.items())[:5]:
        assert rows(mvt, z, x, y) == rows(source.tile_mvt(z, x, y), z, x, y)

    # every feature is in exactly one tile's centroids at each zoom: the counts conserve
    for z in (0, top, top + 1):
        n = sum(sum(r["n_geoms_aggregated"] for r in decode(gdal, mvt, CENTROIDS_LAYER, tz, tx, ty, tmp_path))
                for (tz, tx, ty), mvt in tiles.items() if tz == z)
        assert n == N_POINTS, z


def test_export_pmtiles_zoom_range_and_layers(points_map, gdal, tmp_path):
    summary = points_map.export_pmtiles("pts", tmp_path / "pts.pmtiles", min_zoom=2, max_zoom=3,
                                        layers=("centroids",), columns=["category"])
    header, metadata, tiles = read_archive(tmp_path / "pts.pmtiles")
    assert (summary["min_zoom"], summary["max_zoom"]) == (2, 3)
    assert {z for z, _, _ in tiles} == {2, 3}
    assert [layer["id"] for layer in metadata["vector_layers"]] == [CENTROIDS_LAYER]
    assert set(metadata["vector_layers"][0]["fields"]) <= {"category", "n_geoms_aggregated", "geom_type"}
    (z, x, y), mvt = next(iter(tiles.items()))
    # no features layer (its name is a protobuf string in the tile; asking GDAL for a
    # layer a tile lacks can crash it)
    assert FEATURES_LAYER.encode() not in mvt and CENTROIDS_LAYER.encode() in mvt
    rows = decode(gdal, mvt, CENTROIDS_LAYER, z, x, y, tmp_path)
    assert rows and {"category", "n_geoms_aggregated"} <= set(rows[0]) <= {"geom", "category", "n_geoms_aggregated", "geom_type"}


def test_export_pmtiles_refuses_too_many_tiles(points_map, tmp_path):
    with pytest.raises(ValueError, match=r"max_tiles=10\b.*lower max_zoom"):
        points_map.export_pmtiles("pts", tmp_path / "x.pmtiles", max_zoom=12, max_tiles=10)
    assert not (tmp_path / "x.pmtiles").exists()
    # the DEFAULT max zoom is a guess, so it gives way to the cap instead of raising
    summary = points_map.export_pmtiles("pts", tmp_path / "y.pmtiles", max_tiles=3)
    assert summary["max_zoom"] < default_max_zoom(points_map.sources["pts"])
    assert summary["candidates"] <= 3


def test_export_pmtiles_filtered_or_snapshot(gdal, tmp_path):
    m = Map(render="mvt")
    m.add_data("pts", clustered_points(N_POINTS, clusters=4, spread=1.0, bbox=(-20, -20, 20, 20)))
    f = m.add_filter("pts", "category", filter_type="multiselect")
    m._update_filter_property("pts", f.name, {"selected": [f.selected[0]]})

    def total(path):
        _, metadata, tiles = read_archive(path)
        return metadata, sum(r["n_geoms_aggregated"] for (z, x, y), mvt in tiles.items() if z == 0
                             for r in decode(gdal, mvt, CENTROIDS_LAYER, z, x, y, tmp_path))

    meta, filtered = total(m.export_pmtiles("pts", tmp_path / "f.pmtiles", max_zoom=1)["path"])
    _, everything = total(m.export_pmtiles("pts", tmp_path / "all.pmtiles", max_zoom=1, filtered=False)["path"])
    assert 0 < filtered < everything == N_POINTS
    assert meta["mapso"]["filters"] == [{"name": f.name, "column": "category", "type": "MultiSelectFilter"}]


def test_default_max_zoom_goes_deeper_for_shapes():
    m = Map(render="mvt")
    m.add_data("cells", grid_polygons(30, 30))
    source = m.sources["cells"]
    if source.layout.zoom_levels:
        assert default_max_zoom(source) == min(source.layout.max_zoom_simplified + 3, 16)
    else:  # no pyramid: a fixed default (which gives way to max_tiles)
        assert default_max_zoom(source) == 10


def test_export_html(points_map, tmp_path):
    points_map.add_layer("pts", "circle", layer_name="hidden", properties={"opacity": {"value": 0.2}})
    points_map.update_layer("hidden", visible=False)
    result = points_map.export_html("pts", tmp_path / "site", title="Points <test>")
    page = (tmp_path / "site" / "index.html").read_text()
    assert result["index"] == str(tmp_path / "site" / "index.html")
    assert (tmp_path / "site" / "pts.pmtiles").exists()
    assert "<title>Points &lt;test&gt;</title>" in page
    assert "maplibre-gl@" in page and "pmtiles@" in page
    config = json.loads(re.search(r'id="mapso-config">(.*?)</script>', page, re.S)[1])
    assert config["sources"] == {"pts_pmtiles": "pts.pmtiles"}
    layers = {layer["id"]: layer for layer in config["layers"]}
    assert set(layers) == {"pts_circle_layer", "hidden"}
    for layer in layers.values():
        assert layer["source"] == "pts_pmtiles" and layer["source-layer"] == CENTROIDS_LAYER
    assert layers["hidden"]["layout"]["visibility"] == "none"
    # the live map's paint, colour graded by category
    assert "category" in json.dumps(layers["pts_circle_layer"]["paint"]["circle-color"])
    assert "{{ category }}" in config["tooltips"]["pts_circle_layer"]

    # only the MVT layer the page draws, and the columns its styles and tooltips read
    _, metadata, _ = read_archive(tmp_path / "site" / "pts.pmtiles")
    assert [layer["id"] for layer in metadata["vector_layers"]] == [CENTROIDS_LAYER]
    tooltip_columns = set(re.findall(r"\{\{\s*(\w+)\s*\}\}", config["tooltips"]["pts_circle_layer"]))
    assert set(metadata["vector_layers"][0]["fields"]) <= tooltip_columns | {"category", "n_geoms_aggregated", "geom_type"}


def test_export_html_without_tooltips_writes_only_styled_columns(tmp_path):
    m = Map(render="geojson")  # the render mode doesn't matter: the page always reads tiles
    m.add_data("cells", grid_polygons(8, 8))
    m.add_layer("cells", "fill", properties={"color": {"value": "Hokusai1", "by": "category"}})
    m.export_html(["cells"], tmp_path, tooltips=False)
    page = (tmp_path / "index.html").read_text()
    config = json.loads(re.search(r'id="mapso-config">(.*?)</script>', page, re.S)[1])
    assert config["tooltips"] == {}
    assert config["layers"][0]["source-layer"] == FEATURES_LAYER
    _, metadata, _ = read_archive(tmp_path / "cells.pmtiles")
    assert set(metadata["vector_layers"][0]["fields"]) <= {"category", "n_geoms_aggregated", "geom_type"}


def test_export_html_needs_a_layer(tmp_path):
    m = Map(render="mvt")
    m.add_data("pts", clustered_points(500))
    with pytest.raises(ValueError, match="no layers"):
        m.export_html("pts", tmp_path)
