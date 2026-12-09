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
                 full_res_filter_sql: str | None = None, budget: int = TILE_FEATURE_BUDGET) -> bytes:
        """
        The MVT bytes of tile z/x/y: the features this source renders there under the
        given filters (the same SQL fragments the GeoJSON render takes - see get_data).
        An empty tile is a valid (empty) MVT, never an error.

        `budget` caps the features in one tile, the way RENDER_FEATURE_BUDGET caps a
        viewport: a dense tile steps to a coarser pyramid level until it fits.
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
                                  geometry="geom")

        props = [_property_expr(c, str(t)) for c, t in zip(rel.columns, rel.types, strict=True)
                 if c not in _INTERNAL_COLUMNS]
        props_sql = ", ".join(props) + "," if props else ""
        envelope = f"ST_Extent(ST_TileEnvelope({int(z)}, {int(x)}, {int(y)}))"
        mvt_args = f"{MVT_EXTENT}, 'geom'"
        sql = f"""
            WITH f AS ({rel.sql_query()}),
            features AS (
                SELECT {props_sql}
                    ST_AsMVTGeom(ST_Transform(geom, {_TO_MERCATOR}), {envelope},
                                 {MVT_EXTENT}, {MVT_BUFFER}, true) AS geom
                FROM f
            ),
            centroids AS (
                SELECT {props_sql}
                    ST_AsMVTGeom(ST_Transform(ST_Point(centroid_lng, centroid_lat), {_TO_MERCATOR}),
                                 {envelope}, {MVT_EXTENT}, 0, true) AS geom
                FROM f
                -- half-open, so a centroid on a tile edge belongs to exactly one tile
                WHERE centroid_lng >= {west} AND centroid_lng < {east}
                  AND centroid_lat > {south} AND centroid_lat <= {north}
            )
            SELECT
                (SELECT ST_AsMVT(features, '{FEATURES_LAYER}', {mvt_args}) FROM features
                 WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom))
                || (SELECT ST_AsMVT(centroids, '{CENTROIDS_LAYER}', {mvt_args}) FROM centroids
                    WHERE geom IS NOT NULL)
        """
        tile = self.con.sql(sql).fetchone()[0]
        LOGGER.debug("tile %s %s/%s/%s: %s bytes from %s", getattr(self, "name", "?"), z, x, y,
                     len(tile or b""), plan[0])
        return bytes(tile or b"")
