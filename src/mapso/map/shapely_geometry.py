"""
Geometry without DuckDB's spatial extension, for the places mapso has to run where it
has no build - Pyodide (WASM). Core DuckDB (1.5+) has a GEOMETRY type and converts it
to and from WKB (``ST_GeomFromWKB`` / ``ST_AsWKB``); everything else is shapely,
registered as vectorised arrow UDFs on the connection (like the tile set's GeoJSON
function and the selections' ShapelySelectionSQL).

``wkb_sql(spec, types)`` turns a GeometrySpec found by ``detect_geometry`` (the resolver's
detection, which needs no spatial) into an expression yielding WKB, so a dynamic source
can store a real GEOMETRY column - which ShapelySelectionSQL then selects on.
"""

from __future__ import annotations

import pyarrow as pa
from duckdb import DuckDBPyConnection

from mapso.map.inputs.geometry import GeometrySpec, _q
from mapso.map.sources.tileset import register_geojson_function

# ST_GeometryType's names, by shapely type id
_TYPE_NAMES = ["POINT", "LINESTRING", "LINESTRING", "POLYGON", "MULTIPOINT",
               "MULTILINESTRING", "MULTIPOLYGON", "GEOMETRYCOLLECTION"]


def _from_wkb(wkb: pa.Array):
    import shapely  # Pyodide ships it; imported lazily so a plain map never pays for it

    return shapely.from_wkb(wkb.to_numpy(zero_copy_only=False))


def _wkb(geoms) -> pa.Array:
    import shapely

    return pa.array(shapely.to_wkb(geoms), type=pa.binary())


def _numbers(arr: pa.Array):
    return arr.to_numpy(zero_copy_only=False).astype(float)


def _wkt_to_wkb(wkt: pa.Array) -> pa.Array:
    import shapely

    return _wkb(shapely.from_wkt(wkt.to_numpy(zero_copy_only=False), on_invalid="ignore"))


def _geojson_to_wkb(text: pa.Array) -> pa.Array:
    import shapely

    return _wkb(shapely.from_geojson(text.to_numpy(zero_copy_only=False), on_invalid="ignore"))


def _point_wkb(x: pa.Array, y: pa.Array) -> pa.Array:
    import numpy as np
    import shapely

    xs, ys = _numbers(x), _numbers(y)
    points = shapely.points(xs, ys)
    points[np.isnan(xs) | np.isnan(ys)] = None  # a missing coordinate is no point
    return _wkb(points)


def _line_wkb(ax: pa.Array, ay: pa.Array, bx: pa.Array, by: pa.Array) -> pa.Array:
    import numpy as np
    import shapely

    coords = np.stack([np.stack([_numbers(ax), _numbers(ay)], axis=1),
                       np.stack([_numbers(bx), _numbers(by)], axis=1)], axis=1)
    lines = shapely.linestrings(coords)
    lines[np.isnan(coords).any(axis=(1, 2))] = None
    return _wkb(lines)


def _centroid_wkb(wkb: pa.Array) -> pa.Array:
    import shapely

    return _wkb(shapely.centroid(_from_wkb(wkb)))


def _is_empty(wkb: pa.Array) -> pa.Array:
    import shapely

    geoms = _from_wkb(wkb)
    return pa.array(shapely.is_empty(geoms) | shapely.is_missing(geoms), type=pa.bool_())


def _x(wkb: pa.Array) -> pa.Array:
    import shapely

    return pa.array(shapely.get_x(_from_wkb(wkb)), type=pa.float64())


def _y(wkb: pa.Array) -> pa.Array:
    import shapely

    return pa.array(shapely.get_y(_from_wkb(wkb)), type=pa.float64())


def _geom_type(wkb: pa.Array) -> pa.Array:
    import shapely

    ids = shapely.get_type_id(_from_wkb(wkb))
    return pa.array([_TYPE_NAMES[i] if 0 <= i < len(_TYPE_NAMES) else None for i in ids],
                    type=pa.string())


FUNCTIONS = {
    "mapso_wkt_to_wkb": (_wkt_to_wkb, ["VARCHAR"], "BLOB"),
    "mapso_geojson_to_wkb": (_geojson_to_wkb, ["VARCHAR"], "BLOB"),
    "mapso_point_wkb": (_point_wkb, ["DOUBLE", "DOUBLE"], "BLOB"),
    "mapso_line_wkb": (_line_wkb, ["DOUBLE", "DOUBLE", "DOUBLE", "DOUBLE"], "BLOB"),
    "mapso_centroid_wkb": (_centroid_wkb, ["BLOB"], "BLOB"),
    "mapso_is_empty": (_is_empty, ["BLOB"], "BOOLEAN"),
    "mapso_x": (_x, ["BLOB"], "DOUBLE"),
    "mapso_y": (_y, ["BLOB"], "DOUBLE"),
    "mapso_geom_type": (_geom_type, ["BLOB"], "VARCHAR"),
}


def register_geometry_functions(con: DuckDBPyConnection) -> None:
    """Register the functions above (and the GeoJSON one) on `con`, once."""
    registered = {r[0] for r in con.execute(
        "SELECT function_name FROM duckdb_functions() WHERE function_name LIKE 'mapso_%'"
    ).fetchall()}
    for name, (fn, params, returns) in FUNCTIONS.items():
        if name not in registered:
            con.create_function(name, fn, params, returns, type="arrow")
    register_geojson_function(con)


def wkb_sql(spec: GeometrySpec, types: dict[str, str]) -> str:
    """A SQL expression yielding the WKB of `spec`'s geometry, with no spatial extension.
    Raises for what needs spatial (H3 cells, a reprojection, a hand-written expression)."""
    if spec.crs:
        raise RuntimeError(f"reprojecting from {spec.crs} needs DuckDB's spatial extension, "
                           "which is not available here: pass EPSG:4326 coordinates")
    cols = [_q(c) for c in spec.columns]
    kind = spec.kind
    if kind == "geometry":
        return f"ST_AsWKB({cols[0]})"
    if kind == "wkb":
        return cols[0]
    if kind == "hexwkb":
        return f"from_hex({cols[0]})"
    if kind == "wkt":
        return f"mapso_wkt_to_wkb({cols[0]})"
    if kind == "geojson":
        dtype = types.get(spec.columns[0], "").split("(")[0].upper()
        text = f"to_json({cols[0]})" if dtype == "STRUCT" else f"CAST({cols[0]} AS VARCHAR)"
        return f"mapso_geojson_to_wkb({text})"
    if kind in ("latlon", "xy"):
        lon, lat = cols
        return f"mapso_point_wkb(CAST({lon} AS DOUBLE), CAST({lat} AS DOUBLE))"
    if kind == "line":
        return "mapso_line_wkb(" + ", ".join(f"CAST({c} AS DOUBLE)" for c in cols) + ")"
    raise RuntimeError(f"geometry from {spec.describe()} needs DuckDB's spatial extension, "
                       "which is not available here: give WKT, WKB, GeoJSON, a GEOMETRY "
                       "column or longitude/latitude columns")
