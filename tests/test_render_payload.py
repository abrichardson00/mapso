"""What the browser is sent: lines merged without noding, trimmed coordinates, and
untouched (default) filters that don't count as filtering."""

import json

from mapso import config
from mapso.map import Map
from mapso.synthetic import uniform_points


def _vertices(geojson):
    n = 0
    for f in geojson["features"]:
        g = f.get("geometry") or {}
        if g.get("type") == "LineString":
            n += len(g["coordinates"])
        elif g.get("type") == "MultiLineString":
            n += sum(len(part) for part in g["coordinates"])
    return n


def _crossing_lines(n=400):
    # long lines crossing each other everywhere: a union would node them into segments
    import polars as pl
    wkt = [f"LINESTRING ({i % 20} 0, {20 - i % 20} 20, {i % 7} 10)" for i in range(n)]
    return pl.DataFrame({"geom": wkt, "kind": [f"k{i % 30}" for i in range(n)]})


def test_lines_are_collected_not_noded():
    m = Map(render="geojson")
    m.add_data("l", _crossing_lines())
    src = m.sources["l"]
    tile = src._parquet_files[min(k for k in src._parquet_files if k != "full")]
    stored = m.duckdb_con.sql(f"SELECT SUM(ST_NPoints(geom)) FROM read_parquet('{tile}')").fetchone()[0]
    # the coarsest render merges tile groups per screen bin; it must not ADD vertices
    assert _vertices(src.world_geojson) <= stored


def test_geojson_coordinates_are_trimmed():
    m = Map(render="geojson")
    m.add_data("p", uniform_points(200))
    text = json.dumps(m.sources["p"].world_geojson)
    decimals = [len(tok.split(".")[1]) for tok in text.replace("]", ",").replace("[", ",").split(",")
                if tok.strip().replace(".", "", 1).replace("-", "", 1).isdigit() and "." in tok]
    assert decimals and max(decimals) <= config.GEOJSON_DECIMALS


def test_untouched_filters_are_noops():
    import polars as pl
    df = _crossing_lines().with_columns(speed=pl.int_range(0, 400) / 10)
    m = Map(render="geojson")
    m.add_data("l", df)
    before = m._source_filter_signature("l")
    for col, kind in (("speed", "range"), ("kind", "multiselect")):
        f = m.add_filter("l", col, filter_type=kind)
        assert f.is_noop(), kind
        assert m._source_filter_signature("l") == before, kind  # adding it changes nothing
        assert m._build_source_filter_sql("l", 0) == "", kind   # ...and adds no SQL
    # narrowing makes it real
    m._update_filter_property("l", "l_speed_range", {"range_lower": 5.0})
    assert "speed" in m._build_source_filter_sql("l", 0)
