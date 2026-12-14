"""
The geometry resolver: from an input's schema (and a peek at its first rows) to ONE SQL
expression yielding a DuckDB GEOMETRY in EPSG:4326.

What it recognises, in order of preference:

1. an explicit ``geometry=`` hint - a column name, an ``(lon, lat)`` pair of names, or a
   ready-made :class:`GeometrySpec` with your own SQL expression;
2. a column already typed GEOMETRY (GeoParquet, ST_Read, a DuckDB relation);
3. a column under a conventional geometry name (geom, geometry, wkt, wkb, shape, the_geom,
   h3, ...) decoded by its type: BLOB -> WKB, VARCHAR -> WKT / GeoJSON / hex-WKB / H3 by
   sniffing the values, STRUCT -> GeoJSON, UBIGINT/BIGINT -> H3 cell;
4. any VARCHAR column whose sampled values all parse as WKT (a geometry under a name we
   did not think of);
5. latitude/longitude column pairs: the usual aliases, prefixed pairs (``pickup_lat`` /
   ``pickup_lon``), and ``x``/``y`` - numeric, and range-checked on a sample so a column
   merely named ``lat`` full of ids is rejected. Exactly two prefixed pairs with a
   start/end style vocabulary (from/to, origin/destination, pickup/dropoff, ...) become a
   two-point LINESTRING.

Every decision is logged, and the error when nothing matches lists what was looked at.
``crs=`` reprojects any of the above to EPSG:4326 (``ST_Transform``, x/y axis order).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from duckdb import DuckDBPyConnection

from mapso.logs import LOGGER

# ---- vocabulary -----------------------------------------------------------------------

GEOM_COLUMN_ALIASES = ("geom", "geometry", "wkt", "wkb", "the_geom", "geom_wkt", "geom_wkb",
                       "geometry_wkt", "geometry_wkb", "shape", "geojson", "geo")
H3_COLUMN_ALIASES = ("h3", "h3_index", "h3_cell", "h3index", "h3_id", "hex_id", "hexagon",
                     "cell_id", "h3_9", "h3_8", "h3_7", "h3_10")
LAT_NAMES = ("latitude", "lat", "y_lat", "lat_deg")
LON_NAMES = ("longitude", "lon", "lng", "long", "x_lon", "lon_deg")
# a prefixed pair: <prefix><sep>lat / <prefix><sep>lon
_LAT_SUFFIX = re.compile(r"^(?P<prefix>.*?)(?P<sep>[_\-\s]?)(latitude|lat)$", re.IGNORECASE)
_LON_ALTS = ("longitude", "lon", "lng", "long")
# start/end vocabularies that make two pairs a line, in (from, to) order
_LINE_PAIRS = (
    ("start", "end"), ("from", "to"), ("origin", "destination"), ("origin", "dest"),
    ("pickup", "dropoff"), ("src", "dst"), ("source", "target"), ("begin", "end"),
    ("o", "d"), ("a", "b"), ("dep", "arr"), ("departure", "arrival"),
)

_WKT_RE = re.compile(
    r"^\s*(SRID=\d+;)?\s*(MULTI)?(POINT|LINESTRING|POLYGON)\s*(Z|M|ZM)?\s*(EMPTY|\()"
    r"|^\s*GEOMETRYCOLLECTION\s*(EMPTY|\()", re.IGNORECASE)
_GEOJSON_RE = re.compile(r'^\s*\{\s*"type"\s*:', re.IGNORECASE)
_HEX_WKB_RE = re.compile(r"^(00|01)[0-9A-Fa-f]{16,}$")
_H3_RE = re.compile(r"^8[0-9a-f]{14}$")

GEOMETRY_TYPES = ("GEOMETRY",)
INTEGER_TYPES = ("BIGINT", "UBIGINT", "HUGEINT", "UHUGEINT", "INTEGER", "UINTEGER")
NUMERIC_TYPES = ("DOUBLE", "FLOAT", "DECIMAL", "REAL", "BIGINT", "INTEGER", "SMALLINT",
                 "TINYINT", "HUGEINT", "UBIGINT", "UINTEGER", "USMALLINT", "UTINYINT")


def _q(col: str) -> str:
    return '"' + col.replace('"', '""') + '"'


def _is_numeric(dtype: str) -> bool:
    return dtype.split("(")[0].upper() in NUMERIC_TYPES


# ---- the result -----------------------------------------------------------------------

@dataclass(frozen=True)
class GeometrySpec:
    """A resolved geometry: how to compute the ``geom`` column from the input.

    :param expr: a SQL expression over the input's columns yielding a GEOMETRY in
        EPSG:4326 (any ``crs`` reprojection is already applied).
    :param kind: how it was found ('geometry', 'wkb', 'wkt', 'geojson', 'hexwkb', 'h3',
        'latlon', 'xy', 'line', 'custom').
    :param consumed: input columns REPLACED by ``geom`` (an existing geometry column is
        renamed; lat/lon columns are kept as ordinary data).
    :param columns: the input columns it was derived from (for messages).
    :param crs: the source CRS the expression reprojects from, if any.
    """
    expr: str
    kind: str
    consumed: tuple[str, ...] = ()
    columns: tuple[str, ...] = ()
    crs: str | None = None
    note: str = ""

    def describe(self) -> str:
        cols = ", ".join(self.columns) or "?"
        base = {
            "geometry": f"GEOMETRY column {cols}",
            "wkb": f"WKB in {cols}",
            "hexwkb": f"hex WKB in {cols}",
            "wkt": f"WKT in {cols}",
            "geojson": f"GeoJSON in {cols}",
            "h3": f"H3 cells in {cols}",
            "latlon": f"points from ({cols})",
            "xy": f"points from ({cols})",
            "line": f"lines from ({cols})",
            "custom": f"custom expression over {cols}",
        }.get(self.kind, self.kind)
        crs = f", reprojected from {self.crs}" if self.crs else ""
        return base + crs + (f" - {self.note}" if self.note else "")

    def with_crs(self, crs: str | None) -> GeometrySpec:
        crs = normalise_crs(crs)
        if crs is None or crs.upper() == "EPSG:4326":
            return self
        expr = f"ST_Transform({self.expr}, '{crs}', 'EPSG:4326', always_xy := true)"
        return GeometrySpec(expr, self.kind, self.consumed, self.columns, crs, self.note)


def normalise_crs(crs) -> str | None:
    if crs is None:
        return None
    if isinstance(crs, int):
        return f"EPSG:{crs}"
    s = str(crs).strip()
    return f"EPSG:{s}" if s.isdigit() else s


# ---- probing ----------------------------------------------------------------------------

@dataclass
class _Probe:
    """A small first-rows sample of the columns worth sniffing, fetched in ONE query."""
    con: DuckDBPyConnection
    from_sql: str
    schema: dict[str, str]
    n: int = 200
    _values: dict[str, list] = field(default_factory=dict)

    def values(self, *cols: str) -> dict[str, list]:
        missing = [c for c in cols if c not in self._values]
        if missing:
            sel = ", ".join(_q(c) for c in missing)
            rows = self.con.sql(f"SELECT {sel} FROM {self.from_sql} LIMIT {self.n}").fetchall()
            for i, c in enumerate(missing):
                self._values[c] = [r[i] for r in rows if r[i] is not None]
        return {c: self._values[c] for c in cols}

    def all_match(self, col: str, pattern: re.Pattern) -> bool:
        vals = self.values(col)[col]
        return bool(vals) and all(isinstance(v, str) and pattern.match(v) for v in vals)

    def in_range(self, lat: str, lon: str) -> bool:
        vals = self.values(lat, lon)
        lats, lons = vals[lat], vals[lon]
        if not lats or not lons:
            return False
        try:
            return (all(-90 <= float(v) <= 90 for v in lats)
                    and all(-180 <= float(v) <= 180 for v in lons))
        except (TypeError, ValueError):
            return False


# ---- decoders per column type -----------------------------------------------------------

def _decode_column(col: str, dtype: str, probe: _Probe, allow_h3_by_name: bool) -> GeometrySpec | None:
    """A GeometrySpec reading geometry out of ONE column, or None if the column can't be."""
    q = _q(col)
    base = dtype.split("(")[0].upper()
    if base == "GEOMETRY":
        return GeometrySpec(q, "geometry", (col,), (col,))
    if base == "BLOB":
        return GeometrySpec(f"ST_GeomFromWKB({q})", "wkb", (col,), (col,))
    if base == "STRUCT":
        return GeometrySpec(f"ST_GeomFromGeoJSON(to_json({q}))", "geojson", (col,), (col,))
    if base in INTEGER_TYPES and allow_h3_by_name:
        return GeometrySpec(f"ST_GeomFromText(h3_cell_to_boundary_wkt({q}))", "h3", (col,), (col,))
    if base in ("VARCHAR", "JSON"):
        if probe.all_match(col, _WKT_RE):
            return GeometrySpec(f"ST_GeomFromText({q})", "wkt", (col,), (col,))
        if probe.all_match(col, _GEOJSON_RE):
            return GeometrySpec(f"ST_GeomFromGeoJSON({q})", "geojson", (col,), (col,))
        if probe.all_match(col, _HEX_WKB_RE):
            return GeometrySpec(f"ST_GeomFromHEXWKB({q})", "hexwkb", (col,), (col,))
        if allow_h3_by_name and probe.all_match(col, _H3_RE):
            return GeometrySpec(
                f"ST_GeomFromText(h3_cell_to_boundary_wkt(h3_string_to_h3({q})))",
                "h3", (col,), (col,))
    return None


def _point(lon: str, lat: str, kind: str = "latlon") -> GeometrySpec:
    return GeometrySpec(f"ST_Point({_q(lon)}, {_q(lat)})", kind, (), (lon, lat))


def _line(a_lon, a_lat, b_lon, b_lat) -> GeometrySpec:
    return GeometrySpec(
        f"ST_MakeLine(ST_Point({_q(a_lon)}, {_q(a_lat)}), ST_Point({_q(b_lon)}, {_q(b_lat)}))",
        "line", (), (a_lon, a_lat, b_lon, b_lat))


# ---- lat/lon pair discovery ----------------------------------------------------------------

def _find_latlon_pairs(schema: dict[str, str]) -> list[tuple[str, str, str]]:
    """[(prefix, lat_col, lon_col)] for every latitude column with a matching longitude
    column of the same prefix; prefix '' is a bare lat/lon pair."""
    lower = {c.lower(): c for c in schema}
    pairs = []
    seen = set()
    for lc, actual in lower.items():
        if not _is_numeric(schema[actual]):
            continue
        m = _LAT_SUFFIX.match(lc)
        if not m:
            continue
        prefix, sep = m.group("prefix"), m.group("sep")
        if prefix and not sep and lc not in LAT_NAMES:
            # "flat" ends in "lat" but is not a latitude
            continue
        for alt in _LON_ALTS:
            cand = f"{prefix}{sep}{alt}"
            if cand in lower and _is_numeric(schema[lower[cand]]) and cand != lc:
                key = (actual, lower[cand])
                if key not in seen:
                    seen.add(key)
                    pairs.append((prefix.rstrip("_- "), actual, lower[cand]))
                break
    return pairs


def _xy_pair(schema: dict[str, str]) -> tuple[str, str] | None:
    lower = {c.lower(): c for c in schema}
    for x, y in (("x", "y"), ("x_coord", "y_coord"), ("xcoord", "ycoord"), ("easting", "northing")):
        if x in lower and y in lower and _is_numeric(schema[lower[x]]) and _is_numeric(schema[lower[y]]):
            return lower[x], lower[y]
    return None


# ---- the resolver --------------------------------------------------------------------------

def ensure_h3(con: DuckDBPyConnection) -> None:
    try:
        con.execute("LOAD h3;")
    except Exception:
        try:
            con.execute("INSTALL h3 FROM community; LOAD h3;")
        except Exception as e:
            raise RuntimeError(
                "the input's geometry is an H3 cell column, which needs DuckDB's h3 "
                f"community extension - installing it failed: {e}"
            ) from e


def resolve_geometry(con: DuckDBPyConnection, from_sql: str, schema: list[tuple[str, str]],
                     geometry=None, crs=None, sample_rows: int = 200) -> GeometrySpec:
    """Find (or build) the geometry of the relation `from_sql` (see module docstring).

    :param schema: [(column, DuckDB type)] of the relation.
    :param geometry: an explicit hint - column name, (lon, lat) names, or a GeometrySpec.
    :param crs: the input's CRS when it is not EPSG:4326 (an EPSG code or 'EPSG:xxxx').
    :returns: a GeometrySpec whose ``expr`` yields EPSG:4326 GEOMETRY.
    """
    from mapso.map.helpers import ensure_spatial  # (here: helpers imports mapso.map)
    ensure_spatial(con)
    spec = detect_geometry(con, from_sql, schema, geometry=geometry, crs=crs, sample_rows=sample_rows)
    if spec.kind == "h3":
        ensure_h3(con)
    return spec


def detect_geometry(con: DuckDBPyConnection, from_sql: str, schema: list[tuple[str, str]],
                    geometry=None, crs=None, sample_rows: int = 200) -> GeometrySpec:
    """resolve_geometry without loading spatial: the detection itself only reads a sample
    of plain values, so a caller without the extension (a dynamic source in Pyodide,
    shapely_geometry.wkb_sql) can still use the decision - just not ``spec.expr``."""
    types = dict(schema)
    probe = _Probe(con, from_sql, types, n=sample_rows)
    spec = _resolve(probe, types, geometry).with_crs(crs)
    LOGGER.info("geometry: %s", spec.describe())
    return spec


def _resolve(probe: _Probe, types: dict[str, str], geometry) -> GeometrySpec:
    # 1. explicit
    if geometry is not None:
        return _resolve_explicit(probe, types, geometry)

    lower = {c.lower(): c for c in types}
    looked_at = []

    # 2. a real GEOMETRY column (prefer a conventional name when there are several)
    geom_typed = [c for c, t in types.items() if t.split("(")[0].upper() == "GEOMETRY"]
    if geom_typed:
        by_alias = [c for c in geom_typed if c.lower() in GEOM_COLUMN_ALIASES]
        col = (by_alias or geom_typed)[0]
        return GeometrySpec(_q(col), "geometry", (col,), (col,))

    # 3. conventional names, decoded by type / sniffed
    for alias in (*GEOM_COLUMN_ALIASES, *H3_COLUMN_ALIASES):
        if alias in lower:
            col = lower[alias]
            spec = _decode_column(col, types[col], probe, allow_h3_by_name=alias in H3_COLUMN_ALIASES)
            if spec is not None:
                return spec
            looked_at.append(f"{col} ({types[col]}: not WKT/WKB/GeoJSON)")

    # 4. any VARCHAR column that is entirely WKT
    for col, dtype in types.items():
        if dtype.upper() == "VARCHAR" and probe.all_match(col, _WKT_RE):
            return GeometrySpec(f"ST_GeomFromText({_q(col)})", "wkt", (col,), (col,),
                                note="found by sniffing the values")

    # 5. lat/lon pairs
    pairs = _find_latlon_pairs(types)
    valid = [(p, lat, lon) for p, lat, lon in pairs if probe.in_range(lat, lon)]
    for p, lat, lon in pairs:
        if (p, lat, lon) not in valid:
            looked_at.append(f"{lat}/{lon} (values outside +-90/+-180)")
    bare = [t for t in valid if t[0] == ""]
    if bare:
        _, lat, lon = bare[0]
        return _point(lon, lat)
    if len(valid) == 1:
        _, lat, lon = valid[0]
        return _point(lon, lat)
    if len(valid) == 2:
        by_prefix = {p.lower(): (lat, lon) for p, lat, lon in valid}
        for a, b in _LINE_PAIRS:
            if a in by_prefix and b in by_prefix:
                (a_lat, a_lon), (b_lat, b_lon) = by_prefix[a], by_prefix[b]
                return _line(a_lon, a_lat, b_lon, b_lat)
    if len(valid) > 1:
        looked_at.append("several lat/lon pairs (" + ", ".join(f"{lat}/{lon}" for _, lat, lon in valid)
                         + ") - pass geometry=(lon_col, lat_col) to choose")

    xy = _xy_pair(types)
    if xy is not None:
        x, y = xy
        if probe.in_range(y, x):
            return _point(x, y, kind="xy")
        looked_at.append(f"{x}/{y} (values outside +-180/+-90; pass crs= if projected)")

    raise ValueError(
        "Could not detect a geometry column. Provide one named "
        f"{'/'.join(GEOM_COLUMN_ALIASES[:4])} (WKT, WKB, GeoJSON or a GEOMETRY type), "
        "latitude/longitude columns, or pass geometry='col' / geometry=('lon', 'lat'). "
        + (f"Looked at: {'; '.join(looked_at)}. " if looked_at else "")
        + f"Columns: {list(types)}"
    )


def _resolve_explicit(probe: _Probe, types: dict[str, str], geometry) -> GeometrySpec:
    if isinstance(geometry, GeometrySpec):
        return geometry
    if isinstance(geometry, (tuple, list)):
        if len(geometry) != 2:
            raise ValueError("geometry=(lon, lat) needs exactly two column names")
        lon, lat = geometry
        for c in (lon, lat):
            if c not in types:
                raise ValueError(f"geometry column {c!r} is not in the input (columns: {list(types)})")
        if not probe.in_range(lat, lon) and probe.in_range(lon, lat):
            raise ValueError(
                f"geometry=({lon!r}, {lat!r}) looks swapped: the first name must be the "
                "LONGITUDE (x) column and the second the LATITUDE (y) column"
            )
        return _point(lon, lat)
    if isinstance(geometry, str):
        if geometry not in types:
            lower = {c.lower(): c for c in types}
            if geometry.lower() in lower:
                geometry = lower[geometry.lower()]
            else:
                raise ValueError(f"geometry column {geometry!r} is not in the input (columns: {list(types)})")
        spec = _decode_column(geometry, types[geometry], probe, allow_h3_by_name=True)
        if spec is None:
            sample = probe.values(geometry)[geometry][:3]
            raise ValueError(
                f"geometry column {geometry!r} ({types[geometry]}) holds values I can't decode "
                f"as WKT, WKB, hex WKB, GeoJSON or H3; first values: {sample}"
            )
        return spec
    raise TypeError("geometry= must be a column name, a (lon, lat) pair of names, or a GeometrySpec")
