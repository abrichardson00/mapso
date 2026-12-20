"""The read side: choosing the tile a render reads, building the render and selection
relations, GeoJSON assembly, and the per-zoom filter hooks."""

from __future__ import annotations

import json
import os

from duckdb import DuckDBPyRelation
from maplibre.sources import GeoJSONSource

from mapso.logs import LOGGER
from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT
from mapso.map.sources.parquet.storage import Bbox, geojson_sql

# how an aggregated tile's time bucket is displayed, per granularity
TIME_BUCKET_LABELS = {
    "second": "%Y-%m-%d %H:%M:%S",
    "minute": "%Y-%m-%d %H:%M",
    "hour": "%Y-%m-%d %H:00",
    "day": "%Y-%m-%d",
    "month": "%Y-%m",
    "year": "%Y",
}


def _json_safe(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def relation_schema(relation: DuckDBPyRelation) -> dict[str, str]:
    """Column name -> DuckDB type name."""
    return {name: str(dtype) for name, dtype in zip(relation.columns, relation.types, strict=True)}


def geojson_collections(relation: DuckDBPyRelation) -> tuple[dict, dict]:
    """(features, centroids) FeatureCollections from a relation carrying `geometry`
    GeoJSON text plus centroid_lng/centroid_lat; every other column becomes a property.

    Read with fetchall, not through polars (~330 MB of tab memory in Pyodide)."""
    names = relation.columns
    geometry, lng, lat = (names.index(c) for c in ("geometry", "centroid_lng", "centroid_lat"))
    props_at = [(i, name) for i, name in enumerate(names) if i not in (geometry, lng, lat)]
    features, centroids = [], []
    for row in relation.fetchall():
        props = {name: _json_safe(row[i]) for i, name in props_at}
        features.append({"type": "Feature", "geometry": json.loads(row[geometry]), "properties": props})
        centroids.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [row[lng], row[lat]]},
            "properties": props,
        })
    return ({"type": "FeatureCollection", "features": features},
            {"type": "FeatureCollection", "features": centroids})


class RenderMixin:
    """Expects on ``self``: ``name``, ``con``, ``layout``, ``_encoding`` plus the
    StorageMixin methods."""

    FULL_RES_FALLBACK_MAX_ROWS = 20_000  # a filter matching fewer renders from full.parquet
    RENDER_FEATURE_BUDGET = 75_000  # max features per viewport; denser steps to coarser tiles

    def _can_read_raw(self, bbox: Bbox | None) -> bool:
        """Whether reading full-resolution data for this viewport is affordable.

        Always True locally; a source streaming full resolution remotely overrides it.
        """
        return True

    # ---- selection --------------------------------------------------------------------

    def table_to_fetch(self, zoom: int | float, bbox: Bbox | None = None) -> str:
        """A SQL sub-relation with real geom / centroid, for polygon and click selections."""
        path = self._parquet_for_zoom(zoom)
        return f"(SELECT {self._encoding.selection_projection} FROM {self._read_sql(path, bbox)})"

    def selection_sql(self):
        """The geometry SQL dialect of this source's selections: DuckDB spatial."""
        from mapso.map.selection_sql import SpatialSelectionSQL

        return SpatialSelectionSQL()

    # ---- render plan ------------------------------------------------------------------

    def _budgeted_source(self, zoom, bbox: str, tile_filter: str, raw_filter: str,
                         budget: int | None = None):
        """The finest parquet path, from the zoom-matched one down, whose viewport count is
        within the feature budget. Returns (path, is_raw)."""
        if budget is None:
            budget = self.RENDER_FEATURE_BUDGET
        files = self.layout.parquet_files
        # finest -> coarsest; raw only past the pyramid and when affordable
        candidates: list[tuple[str, bool]] = []
        if self._is_full_res(zoom) and self._can_read_raw(bbox):
            candidates.append((files["full"], True))
        matched = self._matched_zoom_level(zoom)
        for z in sorted(self.layout.zoom_levels, reverse=True):
            if matched < 0 or z <= matched:
                candidates.append((files[z], False))
        if not candidates:  # no simplified tiles at all
            candidates = [(files["full"], True)]

        for path, is_raw in candidates:
            flt = raw_filter if is_raw else tile_filter
            n = self.con.sql(
                f"SELECT COUNT(*) FROM {self._read_sql(path, bbox)} WHERE {bbox} {flt}"
            ).fetchone()[0]
            if n <= budget:
                return path, is_raw
        return candidates[-1]  # coarsest available (best effort if even it is over budget)

    def plan_render(self, zoom: int | float, bbox: str, filter_sql_string: str = "",
                    full_res_filter_sql: str | None = None, budget: int | None = None) -> tuple[str, bool]:
        """The parquet file a render reads: full resolution for a selective filter, else the
        feature-budget walk. Returns (path, is_raw) for build_relation(). `budget` overrides
        RENDER_FEATURE_BUDGET."""
        if full_res_filter_sql is None:
            full_res_filter_sql = filter_sql_string

        full_path = self.layout.parquet_files["full"]
        if full_res_filter_sql.strip() and self._can_read_raw(bbox):
            n = self.con.sql(
                f"SELECT COUNT(*) FROM {self._read_sql(full_path, bbox)} WHERE {bbox} {full_res_filter_sql}"
            ).fetchone()[0]
            if 0 < n <= self.FULL_RES_FALLBACK_MAX_ROWS:
                LOGGER.debug("plan_render: selective filter (%s rows) -> full-res fallback", n)
                return full_path, True

        return self._budgeted_source(zoom, bbox, filter_sql_string, full_res_filter_sql, budget)

    # ---- render relation --------------------------------------------------------------

    def _reaggregate_parts(self, weight_sql: str):
        """SELECT fragments collapsing tile rows to one per (bin x family), and the weighted
        count expression `nw`. A time weight makes the counts fractional."""
        layout = self.layout
        weighted = bool(weight_sql) and weight_sql != "1.0"
        nw = f"(n_geoms_aggregated * ({weight_sql}))" if weighted else "n_geoms_aggregated"

        parts = [f"arg_max({d}, n_geoms_aggregated) AS {d}" for d in layout.dimensions]
        parts += [f"arg_max({p}, n_geoms_aggregated) AS {p}" for p in layout.passthrough]
        for m in layout.measures:
            parts.append(f"SUM({m}_sum * ({weight_sql})) AS {m}_sum" if weighted else f"SUM({m}_sum) AS {m}_sum")
            parts.append(f"SUM({m}_sum * ({weight_sql})) / NULLIF(SUM({nw}), 0) AS {m}"
                         if weighted else f"SUM({m}_sum) / NULLIF(SUM(n_geoms_aggregated), 0) AS {m}")
        parts.append(f"SUM({nw}) AS n_geoms_aggregated" if weighted
                     else "CAST(SUM(n_geoms_aggregated) AS BIGINT) AS n_geoms_aggregated")
        return parts, nw

    def build_relation(self, path: str, is_raw: bool, bbox: str, filter_sql_string: str = "",
                       weight_sql: str = "1.0", full_res_filter_sql: str | None = None,
                       geometry: str = "geojson", labels: bool = False) -> DuckDBPyRelation:
        """The lazy render relation for a (path, is_raw) from plan_render. No count scans.

        A raw path streams stored rows under `full_res_filter_sql`; a tile is re-aggregated
        per (bin x family) under `filter_sql_string`. `geometry` is "geojson" (GeoJSON text)
        or "geom" (GEOMETRY, for vector tiles). `labels` shows bucketed timestamps as their
        bucket's label, for display.
        """
        rel = self._build_relation(path, is_raw, bbox, filter_sql_string, weight_sql,
                                   full_res_filter_sql, geometry)
        return self.time_bucket_labels(rel, is_raw) if labels else rel

    def time_bucket_labels(self, rel: DuckDBPyRelation, is_raw: bool) -> DuckDBPyRelation:
        """`rel` with each bucketed timestamp of an aggregated read shown as its bucket's
        label ("2026" for a year)."""
        buckets = getattr(self.layout, "time_bucket", None) or {}
        cols = [c for c in rel.columns if c in buckets and buckets[c] in TIME_BUCKET_LABELS]
        if is_raw or not cols:
            return rel
        replace = ", ".join(
            f"strftime(\"{c}\", '{TIME_BUCKET_LABELS[buckets[c]]}') AS \"{c}\"" for c in cols)
        return rel.project(f"* REPLACE ({replace})")

    def _build_relation(self, path: str, is_raw: bool, bbox: str, filter_sql_string: str = "",
                        weight_sql: str = "1.0", full_res_filter_sql: str | None = None,
                        geometry: str = "geojson") -> DuckDBPyRelation:
        """build_relation without the display labels (see there)."""
        if geometry not in ("geojson", "geom"):
            raise ValueError(f"geometry must be 'geojson' or 'geom', not {geometry!r}")
        if full_res_filter_sql is None:
            full_res_filter_sql = filter_sql_string

        if is_raw:
            # a source with no tiles has no coarser fallback: render nothing when unaffordable
            blocked = "" if self._can_read_raw(bbox) else " AND false"
            return self.con.sql(f"""
                SELECT {self._encoding.read_projection if geometry == "geojson"
                        else self._encoding.geom_projection}
                FROM {self._read_sql(path, bbox)}
                WHERE {bbox} {full_res_filter_sql}{blocked}
            """)

        LOGGER.debug("build_relation (re-aggregate) from %s", os.path.basename(path))
        parts, nw = self._reaggregate_parts(weight_sql)
        return self.con.sql(f"""
            WITH agg AS (
                SELECT
                    geom_family,
                    {", ".join(parts)},
                    -- lines are COLLECTED into one MULTILINESTRING, not unioned: a union
                    -- nodes them (splits every line at every crossing), which on dense
                    -- tracks multiplied the vertices pushed to the browser (AIS: 812k in
                    -- the tile -> 2.9M after the union, 141 MB of GeoJSON). Drawn, the two
                    -- look the same. Polygons keep the union (overlaps dissolve instead of
                    -- double-shading). FILTERs keep each aggregate to its own family.
                    CASE geom_family
                        WHEN 'POINT' THEN ST_Point(
                            SUM(centroid_lng * {nw}) / NULLIF(SUM({nw}), 0),
                            SUM(centroid_lat * {nw}) / NULLIF(SUM({nw}), 0))
                        WHEN 'LINE' THEN ST_Collect(flatten(
                            list([d.geom for d in ST_Dump({self._encoding.geom_read_expr})])
                            FILTER (WHERE geom_family = 'LINE')))
                        ELSE ST_Union_Agg({self._encoding.geom_read_expr})
                            FILTER (WHERE geom_family NOT IN ('POINT', 'LINE'))
                    END AS geom
                FROM {self._read_sql(path, bbox)}
                WHERE {bbox} {filter_sql_string}
                GROUP BY lon_bin, lat_bin, geom_family
            )
            SELECT
                * EXCLUDE geom,
                {geojson_sql('geom') + " AS geometry" if geometry == "geojson" else "geom"},
                CASE WHEN geom_family = 'POINT' THEN 0.0 ELSE ST_Area_Spheroid(geom) END AS area,
                CAST(ST_GeometryType(geom) AS VARCHAR) AS geom_type,
                ST_X(ST_Centroid(geom)) AS centroid_lng,
                ST_Y(ST_Centroid(geom)) AS centroid_lat
            FROM agg
            WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
        """)

    def get_data(self, zoom: int | float, bounds_wkt: str, filter_sql_string: str = "",
                 weight_sql: str = "1.0", full_res_filter_sql: str | None = None,
                 labels: bool = False) -> DuckDBPyRelation:
        """A lazy relation of the features to render at this zoom/viewport.

        Full resolution (or a selective filter) streams the real features; otherwise the
        zoom's tile is re-aggregated. `filter_sql_string` applies to tiles,
        `full_res_filter_sql` (default the same) to full resolution.
        """
        bbox = self.bbox_sql(bounds_wkt)
        path, is_raw = self.plan_render(zoom, bbox, filter_sql_string, full_res_filter_sql)
        return self.build_relation(path, is_raw, bbox, filter_sql_string, weight_sql, full_res_filter_sql,
                                   labels=labels)

    def get_full_resolution_data(self, bounds_wkt: str, filter_sql_string: str = "") -> DuckDBPyRelation:
        """Every full-resolution feature in the viewport, with no feature budget."""
        bbox = self.bbox_sql(bounds_wkt)
        return self.build_relation(self.layout.parquet_files["full"], True, bbox,
                                   filter_sql_string, "1.0", filter_sql_string)

    # ---- GeoJSON ----------------------------------------------------------------------

    def set_geojson_data(self, data: DuckDBPyRelation):
        """Assemble GeoJSON FeatureCollections (features + centroids) from a relation carrying
        `geometry` text and centroid_lng/lat."""
        self.data_geojson, self.data_centroid_geojson = geojson_collections(data)
        self.data_schema = relation_schema(data)

    def _setup_render(self):
        initial_data = self.get_data(0, GLOBAL_MAP_BOUNDS_WKT, labels=True)
        if getattr(self, "render", "geojson") == "mvt":
            # vector tiles: no whole-world GeoJSON, only its schema
            self.data_schema = relation_schema(initial_data)
            self.snapshot_world_cache()
            self.maplibre_source = None
            self.maplibre_centroid_source = None
            return
        self.set_geojson_data(initial_data)
        # cached for re-pushes on returning to the whole-world view
        self.snapshot_world_cache()
        self.maplibre_source = GeoJSONSource(data=self.data_geojson)
        self.maplibre_centroid_source = GeoJSONSource(data=self.data_centroid_geojson)

    def snapshot_world_cache(self):
        """Take the current (just-pushed) GeoJSON as the whole-world cache."""
        self.world_geojson = self.data_geojson
        self.world_centroid_geojson = self.data_centroid_geojson
        self.world_schema = self.data_schema

    # ---- filtering hooks (used by Map to build per-zoom filter SQL) -------------------

    def _bucketed_time_range(self, filter, zoom):
        """(granularity, col, lo, hi) when `filter` is a timestamp range on a bucketed
        dimension rendered from an aggregated tile; None otherwise."""
        if (
            getattr(filter, "filter_type", None) == "range"
            and getattr(filter, "is_timestamp", False)
            and filter.column in self.layout.time_bucket
            and not self._is_full_res(zoom)
        ):
            return (self.layout.time_bucket[filter.column], filter.column,
                    filter._sql_literal(filter.range_lower), filter._sql_literal(filter.range_upper))
        return None

    def render_filter_condition(self, filter, zoom) -> str:
        """The filter's SQL for this zoom: a time range on a bucketed dimension is widened
        to whole buckets on aggregated tiles."""
        bucketed = self._bucketed_time_range(filter, zoom)
        if bucketed is None:
            return filter.to_sql_condition()
        gran, col, lo, hi = bucketed
        return f"({col} BETWEEN date_trunc('{gran}', {lo}) AND date_trunc('{gran}', {hi}))"

    def render_time_weight(self, filter, zoom) -> str:
        """Per-row weight in [0, 1]: the fraction of a time bucket the filter's range covers
        (assumes data is even within a bucket). "1.0" when it doesn't apply."""
        bucketed = self._bucketed_time_range(filter, zoom)
        if bucketed is None:
            return "1.0"
        gran, col, lo, hi = bucketed
        nxt = f"({col} + INTERVAL '1 {gran}')"
        return (
            f"(greatest(0.0, epoch(least({nxt}, {hi})) - epoch(greatest({col}, {lo}))) "
            f"/ nullif(epoch({nxt}) - epoch({col}), 0))"
        )
