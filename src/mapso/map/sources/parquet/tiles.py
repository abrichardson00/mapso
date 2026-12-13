"""
The vector-tile read: one Mapbox Vector Tile (MVT) per (z, x, y), encoded by DuckDB's
spatial extension (``ST_AsMVT``, DuckDB >= 1.5).

A tile is the SAME render as a viewport read (``plan_render`` + ``build_relation``), with
the tile's bounds as the viewport: the zoom-matched pyramid level, the feature budget
stepping to a coarser level, the selective-filter fallback to full resolution, the
bucketed-time widening and weighting all apply unchanged. Only the encoding differs:
instead of GeoJSON text the geometries are projected to web mercator, clipped and
quantised to the tile grid (``ST_AsMVTGeom``) and packed as protobuf.

Each tile holds two MVT layers, concatenated (an MVT is a list of layers, so two encoded
tiles appended are one valid tile):

- ``features``: the geometries, buffered past the tile edge so lines and polygons join
  up seamlessly with their neighbours.
- ``centroids``: one point per feature, for the circle / text layers that draw features
  at their centroid. Only centroids strictly INSIDE the tile, so a label is never drawn
  twice by two neighbouring tiles.
"""

from __future__ import annotations

import math

from mapso.logs import LOGGER
from mapso.map.config import MVT_BUFFER, MVT_EXTENT, TILE_FEATURE_BUDGET
from mapso.map.helpers import ensure_spatial
from mapso.map.sources.parquet.storage import bbox_sql_from_numbers

# the two MVT layers every tile carries (layers name them as their source-layer)
FEATURES_LAYER = "features"
CENTROIDS_LAYER = "centroids"

# columns that are render bookkeeping rather than data: not sent as tile properties
# (geom_type IS sent - add_geometry_layer's sublayers filter on it)
def _as_mvt_geom(geom_sql: str, envelope: str, buffer: int) -> str:
    """ST_AsMVTGeom, never handed a NULL. DuckDB spatial (1.5.6) reads a NULL geometry
    that shares a vector with non-NULL ones as a blob: "Unsupported geometry type <n>"
    (n is whatever bytes it finds) or "Unexpected end of binary data", failing the whole
    tile - drawn as an empty square. A zero-length line (a vessel's two identical
    positions) has an empty centroid, so a NULL centroid_lng, and a WHERE on the
    centroid does not keep it away: the projection can be evaluated before the filter.
    CASE only evaluates its branch for the rows that take it."""
    return (f"CASE WHEN ({geom_sql}) IS NOT NULL THEN "
            f"ST_AsMVTGeom({geom_sql}, {envelope}, {MVT_EXTENT}, {buffer}, true) END")


_INTERNAL_COLUMNS = {"geom", "geometry", "centroid", "centroid_lng", "centroid_lat",
                     "lon_bin", "lat_bin", "geom_family", "xmin", "xmax", "ymin", "ymax"}

# the property types ST_AsMVT accepts as they are; anything else is cast
_MVT_NATIVE_TYPES = {"VARCHAR", "FLOAT", "DOUBLE", "INTEGER", "BIGINT", "BOOLEAN"}
_MVT_INTEGER_CASTS = {"TINYINT", "SMALLINT", "UTINYINT", "USMALLINT"}
_MVT_DOUBLE_CASTS = {"HUGEINT", "UHUGEINT", "UINTEGER", "UBIGINT"}

_TO_MERCATOR = "'EPSG:4326', 'EPSG:3857', always_xy := true"


def tile_bounds(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """(west, south, east, north) of web-mercator tile z/x/y, in degrees."""
    n = 2 ** z

    def lat(row: float) -> float:
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * row / n))))

    return x / n * 360.0 - 180.0, lat(y + 1), (x + 1) / n * 360.0 - 180.0, lat(y)


def _property_expr(column: str, type_name: str) -> str:
    """A SELECT fragment giving `column` as a type ST_AsMVT can encode."""
    quoted = '"' + column.replace('"', '""') + '"'
    if type_name in _MVT_NATIVE_TYPES:
        return quoted
    if type_name in _MVT_INTEGER_CASTS:
        return f"CAST({quoted} AS INTEGER) AS {quoted}"
    if type_name in _MVT_DOUBLE_CASTS or type_name.startswith("DECIMAL"):
        return f"CAST({quoted} AS DOUBLE) AS {quoted}"
    # dates and timestamps as ISO text, the same values the GeoJSON path shows
    return f"CAST({quoted} AS VARCHAR) AS {quoted}"


class TileMixin:
    """Expects on ``self``: ``con`` plus the RenderMixin methods."""

    def tile_mvt(self, z: int, x: int, y: int, filter_sql_string: str = "", weight_sql: str = "1.0",
                 full_res_filter_sql: str | None = None, budget: int = TILE_FEATURE_BUDGET,
                 layers: tuple[str, ...] = (FEATURES_LAYER, CENTROIDS_LAYER),
                 columns=None) -> bytes:
        """
        The MVT bytes of tile z/x/y: the features this source renders there under the
        given filters (the same SQL fragments the GeoJSON render takes - see get_data).
        An empty tile is a valid (empty) MVT, never an error.

        `budget` caps the features in one tile, the way RENDER_FEATURE_BUDGET caps a
        viewport: a dense tile steps to a coarser pyramid level until it fits.

        `layers` and `columns` trim the tile for a static export (static_export.py), which
        knows what its page draws: only these MVT layers, and only these properties
        (n_geoms_aggregated and geom_type are always kept - styles and sublayers read
        them). The live map sends everything.
        """
        ensure_spatial(self.con)  # ST_AsMVT, ST_Transform
        west, south, east, north = tile_bounds(z, x, y)
        # read a little past the tile, so a line or polygon crossing its edge is included
        # and clipped by ST_AsMVTGeom (which keeps the same buffer, in tile units)
        pad = MVT_BUFFER / MVT_EXTENT
        dx, dy = (east - west) * pad, (north - south) * pad
        bbox = bbox_sql_from_numbers(west - dx, max(south - dy, -90.0), east + dx, min(north + dy, 90.0))

        plan = self.plan_render(z, bbox, filter_sql_string, full_res_filter_sql, budget=budget)
        rel = self.build_relation(*plan, bbox, filter_sql_string, weight_sql, full_res_filter_sql,
                                  geometry="geom", labels=True)

        keep = None if columns is None else {*columns, "n_geoms_aggregated", "geom_type"}
        props = [_property_expr(c, str(t)) for c, t in zip(rel.columns, rel.types, strict=True)
                 if c not in _INTERNAL_COLUMNS and (keep is None or c in keep)]
        props_sql = ", ".join(props) + "," if props else ""
        envelope = f"ST_Extent(ST_TileEnvelope({int(z)}, {int(x)}, {int(y)}))"
        mvt_args = f"{MVT_EXTENT}, 'geom'"
        # Snapping a valid polygon to the tile's integer grid can make it invalid, and GEOS
        # then throws while clipping it (TopologyException: "side location conflict",
        # "unable to assign free hole to a shell") - a few features per coarse tile of
        # Overture land use. One such feature used to fail the WHOLE tile, which the
        # widget draws as an empty square. TRY keeps the error to that feature: it is
        # retried made valid, and dropped from this tile only if that fails too.
        mercator = f"ST_Transform(geom, {_TO_MERCATOR})"
        mvt_geom = (
            f"coalesce("
            f"TRY({_as_mvt_geom(mercator, envelope, MVT_BUFFER)}), "
            # ST_MakeValid may return a collection (a polygon plus stray lines), which
            # ST_AsMVT rejects: keep only the parts of the feature's own dimension
            f"TRY({_as_mvt_geom(f'ST_CollectionExtract(ST_MakeValid({mercator}), ST_Dimension(geom) + 1)', envelope, MVT_BUFFER)}))"
        )
        centroid = f"ST_Transform(ST_Point(centroid_lng, centroid_lat), {_TO_MERCATOR})"
        parts = []
        if FEATURES_LAYER in layers:
            parts.append(f"""(SELECT ST_AsMVT(features, '{FEATURES_LAYER}', {mvt_args}) FROM features
                 WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom))""")
        if CENTROIDS_LAYER in layers:
            parts.append(f"""(SELECT ST_AsMVT(centroids, '{CENTROIDS_LAYER}', {mvt_args}) FROM centroids
                    WHERE geom IS NOT NULL)""")
        if not parts:
            raise ValueError(f"layers must name {FEATURES_LAYER!r} and/or {CENTROIDS_LAYER!r}, not {layers!r}")
        sql = f"""
            WITH f AS ({rel.sql_query()}),
            features AS (
                SELECT {props_sql}
                    {mvt_geom} AS geom
                FROM f
            ),
            centroids AS (
                SELECT {props_sql}
                    {_as_mvt_geom(centroid, envelope, 0)} AS geom
                FROM f
                -- half-open, so a centroid on a tile edge belongs to exactly one tile
                WHERE centroid_lng >= {west} AND centroid_lng < {east}
                  AND centroid_lat > {south} AND centroid_lat <= {north}
            )
            SELECT {" || ".join(parts)}
        """
        tile = self.con.sql(sql).fetchone()[0]
        LOGGER.debug("tile %s %s/%s/%s: %s bytes from %s", getattr(self, "name", "?"), z, x, y,
                     len(tile or b""), plan[0])
        return bytes(tile or b"")
