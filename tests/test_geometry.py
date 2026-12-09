"""
The geometry resolver (mapso.map.inputs.geometry), which replaced preprocess_df: from an
input's schema + a peek at its rows to ONE SQL expression yielding EPSG:4326 GEOMETRY.

The resolver never materialises a frame, so these tests go through the same two calls
add_data makes - resolve() to get a FROM fragment, resolve_geometry() to get the
expression - and then evaluate the expression in DuckDB.
"""

import geopandas as gpd
import pandas as pd
import polars as pl
import pytest
from shapely.geometry import LineString, Point

from mapso.map.helpers import ensure_spatial, spatial_duckdb_connect
from mapso.map.inputs import resolve, resolve_geometry
from mapso.map.inputs.geometry import GeometrySpec


@pytest.fixture
def con():
    return ensure_spatial(spatial_duckdb_connect())  # these tests write ST_* SQL themselves


def spec_for(con, obj, **kwargs) -> tuple[str, GeometrySpec]:
    """(from_sql, spec) for `obj`, exactly as add_data resolves it."""
    data_input = resolve(obj, con)
    from_sql = data_input.from_sql(con)
    return from_sql, resolve_geometry(con, from_sql, data_input.schema(con), **kwargs)


def geoms(con, obj, **kwargs) -> list[str]:
    """The resolved geometry of every row, as WKT, in input order."""
    from_sql, spec = spec_for(con, obj, **kwargs)
    return [r[0] for r in con.sql(f"SELECT ST_AsText({spec.expr}) FROM {from_sql}").fetchall()]


# ---- lat/lon pairs ---------------------------------------------------------------------

def test_latlon_polars_mixed_case(con):
    # POINT is (lon lat) order
    assert geoms(con, pl.DataFrame({"Latitude": [1.0], "Longitude": [3.0], "v": [10]})) \
        == ["POINT (3 1)"]


@pytest.mark.parametrize("lat_name,lon_name", [("lat", "lon"), ("lat", "lng"), ("lat", "long"),
                                               ("latitude", "longitude")])
def test_latlon_aliases(con, lat_name, lon_name):
    assert geoms(con, pd.DataFrame({lat_name: [5.0], lon_name: [6.0]})) == ["POINT (6 5)"]


def test_latlon_columns_are_kept_as_data(con):
    """Unlike an existing geometry column, lat/lon are ordinary columns too - a user may
    well want to filter or colour by them."""
    _, spec = spec_for(con, pl.DataFrame({"lat": [1.0], "lon": [2.0]}))
    assert spec.kind == "latlon" and spec.consumed == ()


def test_prefixed_latlon_pair(con):
    assert geoms(con, pl.DataFrame({"pickup_lat": [1.0], "pickup_lon": [2.0], "fare": [9]})) \
        == ["POINT (2 1)"]


def test_xy_pair(con):
    _, spec = spec_for(con, pl.DataFrame({"x": [2.0], "y": [1.0]}))
    assert spec.kind == "xy"


def test_start_end_pairs_become_a_line(con):
    df = pl.DataFrame({"start_lat": [0.0], "start_lon": [0.0],
                       "end_lat": [1.0], "end_lon": [1.0]})
    assert geoms(con, df) == ["LINESTRING (0 0, 1 1)"]


def test_a_lat_named_column_of_ids_is_rejected(con):
    # named like a coordinate pair, but the values are out of range - so not geometry
    with pytest.raises(ValueError, match="Could not detect a geometry column"):
        geoms(con, pl.DataFrame({"lat": [4000.0], "lon": [9000.0]}))


def test_ambiguous_pairs_ask_for_an_explicit_choice(con):
    df = pl.DataFrame({"home_lat": [1.0], "home_lon": [2.0],
                       "work_lat": [3.0], "work_lon": [4.0]})
    with pytest.raises(ValueError, match=r"pass geometry=\(lon_col, lat_col\)"):
        geoms(con, df)


# ---- encoded geometry columns ----------------------------------------------------------

def test_wkt_under_a_conventional_name(con):
    _, spec = spec_for(con, pl.DataFrame({"geometry": ["POINT (1 2)"], "v": [1]}))
    assert spec.kind == "wkt"
    # an existing geometry column is REPLACED by geom rather than kept alongside it
    assert spec.consumed == ("geometry",)


def test_wkt_under_an_unconventional_name_is_sniffed(con):
    _, spec = spec_for(con, pl.DataFrame({"track": ["LINESTRING (0 0, 1 1)"], "v": [1]}))
    assert spec.kind == "wkt" and spec.columns == ("track",)


def test_geojson_column(con):
    geom = '{"type": "Point", "coordinates": [1, 2]}'
    assert geoms(con, pl.DataFrame({"geometry": [geom]})) == ["POINT (1 2)"]


def test_wkb_blob_column(con):
    con.execute("CREATE TABLE t AS SELECT ST_AsWKB(ST_Point(1, 2)) AS geometry, 5 AS v")
    assert geoms(con, "t") == ["POINT (1 2)"]


def test_hex_wkb_column(con):
    con.execute("CREATE TABLE t AS SELECT ST_AsHEXWKB(ST_Point(1, 2)) AS geometry")
    _, spec = spec_for(con, "t")
    assert spec.kind == "hexwkb"


def test_native_geometry_column_is_used_as_is(con):
    con.execute("CREATE TABLE t AS SELECT ST_Point(1, 2) AS geom, 5 AS v")
    _, spec = spec_for(con, "t")
    assert spec.kind == "geometry"


# ---- frames carrying their own geometry ------------------------------------------------

def test_geopandas_geodataframe(con):
    gdf = gpd.GeoDataFrame({"v": [1, 2]}, geometry=[Point(1, 2), Point(3, 4)], crs=4326)
    assert geoms(con, gdf) == ["POINT (1 2)", "POINT (3 4)"]


def test_geopandas_lines(con):
    gdf = gpd.GeoDataFrame({"v": [1]}, geometry=[LineString([(0, 0), (1, 1)])], crs=4326)
    assert geoms(con, gdf) == ["LINESTRING (0 0, 1 1)"]


# ---- explicit hints --------------------------------------------------------------------

def test_explicit_column_name(con):
    df = pl.DataFrame({"a": ["POINT (1 2)"], "b": ["POINT (3 4)"]})
    assert geoms(con, df, geometry="b") == ["POINT (3 4)"]


def test_explicit_column_name_is_case_insensitive(con):
    assert geoms(con, pl.DataFrame({"Shape": ["POINT (1 2)"]}), geometry="shape") == ["POINT (1 2)"]


def test_explicit_lon_lat_pair(con):
    df = pl.DataFrame({"home_lat": [1.0], "home_lon": [2.0],
                       "work_lat": [3.0], "work_lon": [4.0]})
    assert geoms(con, df, geometry=("work_lon", "work_lat")) == ["POINT (4 3)"]


def test_explicit_pair_the_wrong_way_round_is_caught(con):
    # lon out of latitude's range: unambiguously swapped, so say so rather than build
    # points in the sea
    df = pl.DataFrame({"lat": [1.0], "lon": [170.0]})
    with pytest.raises(ValueError, match="looks swapped"):
        geoms(con, df, geometry=("lat", "lon"))


def test_explicit_missing_column_names_the_columns(con):
    with pytest.raises(ValueError, match="is not in the input"):
        geoms(con, pl.DataFrame({"a": [1]}), geometry="nope")


def test_explicit_undecodable_column_shows_its_values(con):
    with pytest.raises(ValueError, match="can't decode"):
        geoms(con, pl.DataFrame({"a": ["not a geometry"]}), geometry="a")


def test_custom_geometry_spec_is_used_verbatim(con):
    spec = GeometrySpec("ST_Point(lng_e7 / 1e7, lat_e7 / 1e7)", "custom")
    df = pl.DataFrame({"lat_e7": [10_000_000], "lng_e7": [20_000_000]})
    assert geoms(con, df, geometry=spec) == ["POINT (2 1)"]


# ---- crs -------------------------------------------------------------------------------

def test_crs_is_reprojected_to_4326(con):
    # British National Grid: the origin-ish easting/northing of central London
    df = pl.DataFrame({"geometry": ["POINT (530000 180000)"]})
    (lon, lat), = con.sql(
        f"SELECT ST_X(g), ST_Y(g) FROM (SELECT {spec_for(con, df, crs=27700)[1].expr} AS g "
        f"FROM {resolve(df, con).from_sql(con)})"
    ).fetchall()
    assert -0.2 < lon < 0.0 and 51.4 < lat < 51.6


def test_crs_4326_is_not_transformed(con):
    _, spec = spec_for(con, pl.DataFrame({"lat": [1.0], "lon": [2.0]}), crs=4326)
    assert "ST_Transform" not in spec.expr


# ---- nothing found ---------------------------------------------------------------------

def test_no_geometry_raises(con):
    with pytest.raises(ValueError, match="Could not detect a geometry column"):
        geoms(con, pl.DataFrame({"a": [1]}))


def test_no_geometry_error_lists_the_columns(con):
    with pytest.raises(ValueError, match=r"Columns: \['a', 'b'\]"):
        geoms(con, pl.DataFrame({"a": [1], "b": ["x"]}))
