"""
The geometry SQL a drawn-polygon or click selection runs (mixins/selection.py), in two
dialects - one per kind of source:

- SpatialSelectionSQL: DuckDB's spatial extension (ST_Intersects, ST_Intersection, ...).
  Every source built by mapso uses it.
- ShapelySelectionSQL: no spatial extension at all - the same operations as DuckDB
  functions backed by shapely (vectorised, as arrow UDFs), plus a numeric bbox prefilter on
  the stored xmin/xmax/ymin/ymax so shapely only sees the candidates. A tile set
  (sources/tileset.py) uses it, which is what gives a map in Pyodide, where spatial has no
  build, polygon and click selections.

The two agree on results for the selections' purposes: planar (lon/lat degree) geometry,
geometry returned as WKT text. A source chooses its dialect (`selection_sql()`); the
selection code only composes SQL from these methods.
"""

from __future__ import annotations

import pyarrow as pa
from duckdb import DuckDBPyConnection

from mapso.map.helpers import ensure_spatial
from mapso.map.sources.parquet.storage import Bbox, bbox_sql_from_numbers


def _wkt_literal(wkt: str) -> str:
    return "'" + wkt.replace("'", "''") + "'"


class SpatialSelectionSQL:
    """Selections on DuckDB's spatial extension: `geom` is a GEOMETRY column."""

    def prepare(self, con: DuckDBPyConnection) -> None:
        ensure_spatial(con)  # selections clip/pick with ST_* functions

    def envelope(self, wkt: str, pad: float = 0.0) -> Bbox | None:
        """A bbox to narrow the read with, or None (the spatial predicates are exact and
        a built source's read is already viewport-independent)."""
        return None

    def _shape(self, wkt: str) -> str:
        return f"ST_GeomFromText({_wkt_literal(wkt)})"

    def intersects(self, geom: str, wkt: str) -> str:
        return f"ST_Intersects({geom}, {self._shape(wkt)})"

    def intersection_wkt(self, geom: str, wkt: str) -> str:
        return f"ST_AsText(ST_Intersection({geom}, {self._shape(wkt)}))"

    def intersection_centroid_wkt(self, geom: str, wkt: str) -> str:
        return f"ST_AsText(ST_Centroid(ST_Intersection({geom}, {self._shape(wkt)})))"

    def as_wkt(self, geom: str) -> str:
        return f"ST_AsText({geom})"

    def centroid_wkt(self, geom: str) -> str:
        return f"ST_AsText(ST_Centroid({geom}))"

    def within(self, geom: str, wkt: str, distance: float) -> str:
        return f"ST_DWithin({geom}, {self._shape(wkt)}, {distance})"

    def distance(self, geom: str, wkt: str) -> str:
        return f"ST_Distance({geom}, {self._shape(wkt)})"


# ---- without spatial ---------------------------------------------------------------------

def _geoms(wkb: pa.Array):
    import shapely  # Pyodide ships it; imported lazily like tileset._wkb_to_geojson

    return shapely.from_wkb(wkb.to_numpy(zero_copy_only=False))


def _shapes(wkt: pa.Array):
    import shapely

    return shapely.from_wkt(wkt.to_numpy(zero_copy_only=False))


def _to_wkt(geoms) -> pa.Array:
    import shapely

    empty = shapely.is_empty(geoms) | shapely.is_missing(geoms)
    text = shapely.to_wkt(geoms, rounding_precision=-1)
    return pa.array([None if e else t for e, t in zip(empty, text, strict=True)], type=pa.string())


def _intersects(wkb: pa.Array, wkt: pa.Array) -> pa.Array:
    import shapely

    return pa.array(shapely.intersects(_geoms(wkb), _shapes(wkt)), type=pa.bool_())


def _intersection_wkt(wkb: pa.Array, wkt: pa.Array) -> pa.Array:
    import shapely

    return _to_wkt(shapely.intersection(_geoms(wkb), _shapes(wkt)))


def _intersection_centroid_wkt(wkb: pa.Array, wkt: pa.Array) -> pa.Array:
    import shapely

    return _to_wkt(shapely.centroid(shapely.intersection(_geoms(wkb), _shapes(wkt))))


def _as_wkt(wkb: pa.Array) -> pa.Array:
    return _to_wkt(_geoms(wkb))


def _centroid_wkt(wkb: pa.Array) -> pa.Array:
    import shapely

    return _to_wkt(shapely.centroid(_geoms(wkb)))


def _distance(wkb: pa.Array, wkt: pa.Array) -> pa.Array:
    import shapely

    return pa.array(shapely.distance(_geoms(wkb), _shapes(wkt)), type=pa.float64())


class ShapelySelectionSQL(SpatialSelectionSQL):
    """Selections without the spatial extension: `geom` is core DuckDB's GEOMETRY (as a
    GeoParquet tile set stores it), read as WKB with core's ST_AsWKB."""

    FUNCTIONS = {
        "mapso_intersects": (_intersects, ["BLOB", "VARCHAR"], "BOOLEAN"),
        "mapso_intersection_wkt": (_intersection_wkt, ["BLOB", "VARCHAR"], "VARCHAR"),
        "mapso_intersection_centroid_wkt": (_intersection_centroid_wkt, ["BLOB", "VARCHAR"], "VARCHAR"),
        "mapso_as_wkt": (_as_wkt, ["BLOB"], "VARCHAR"),
        "mapso_centroid_wkt": (_centroid_wkt, ["BLOB"], "VARCHAR"),
        "mapso_distance": (_distance, ["BLOB", "VARCHAR"], "DOUBLE"),
    }

    def prepare(self, con: DuckDBPyConnection) -> None:
        registered = {r[0] for r in con.execute(
            "SELECT function_name FROM duckdb_functions() WHERE function_name LIKE 'mapso_%'"
        ).fetchall()}
        for name, (fn, params, returns) in self.FUNCTIONS.items():
            if name not in registered:
                con.create_function(name, fn, params, returns, type="arrow")

    def envelope(self, wkt: str, pad: float = 0.0) -> Bbox:
        import shapely

        west, south, east, north = shapely.from_wkt(wkt).bounds
        return bbox_sql_from_numbers(west - pad, south - pad, east + pad, north + pad)

    @staticmethod
    def _wkb(geom: str) -> str:
        return f"ST_AsWKB({geom})"  # core DuckDB (1.5+), no spatial needed

    def intersects(self, geom: str, wkt: str) -> str:
        return f"mapso_intersects({self._wkb(geom)}, {_wkt_literal(wkt)})"

    def intersection_wkt(self, geom: str, wkt: str) -> str:
        return f"mapso_intersection_wkt({self._wkb(geom)}, {_wkt_literal(wkt)})"

    def intersection_centroid_wkt(self, geom: str, wkt: str) -> str:
        return f"mapso_intersection_centroid_wkt({self._wkb(geom)}, {_wkt_literal(wkt)})"

    def as_wkt(self, geom: str) -> str:
        return f"mapso_as_wkt({self._wkb(geom)})"

    def centroid_wkt(self, geom: str) -> str:
        return f"mapso_centroid_wkt({self._wkb(geom)})"

    def within(self, geom: str, wkt: str, distance: float) -> str:
        return f"mapso_distance({self._wkb(geom)}, {_wkt_literal(wkt)}) <= {distance}"

    def distance(self, geom: str, wkt: str) -> str:
        return f"mapso_distance({self._wkb(geom)}, {_wkt_literal(wkt)})"
