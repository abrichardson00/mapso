"""
The read side: choosing which tile a render reads (the feature budget, the selective-filter
fallback), building the render relation (raw rows, or a per-(bin x family) re-aggregation
of a tile), the selection relation, GeoJSON assembly, and the filter hooks the Map uses to
build per-zoom filter SQL.
"""

from __future__ import annotations

import json
import os

import polars as pl
from duckdb import DuckDBPyRelation
from maplibre.sources import GeoJSONSource

from mapso.logs import LOGGER
from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT
from mapso.map.sources.parquet.storage import Bbox, geojson_sql


# How an aggregated tile's time bucket is SHOWN (a tooltip, a label): at the granularity it
# was truncated to (classify.TIME_GRANULARITIES). Stored as the bucket's start, a year
# bucket printed as a timestamp - "2026-01-01 00:00:00" - reads as a precise time that no
# feature in the bin has.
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


def geojson_collections(frame: pl.DataFrame) -> tuple[dict, dict]:
    """(features, centroids) FeatureCollections from a frame carrying `geometry` GeoJSON
    text plus centroid_lng/centroid_lat; every other column becomes a property."""
    features, centroids = [], []
    for row in frame.iter_rows(named=True):
        props = {k: _json_safe(v) for k, v in row.items()
                 if k not in ("geometry", "centroid_lng", "centroid_lat")}
        features.append({"type": "Feature", "geometry": json.loads(row["geometry"]), "properties": props})
        centroids.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [row["centroid_lng"], row["centroid_lat"]]},
            "properties": props,
        })
    return ({"type": "FeatureCollection", "features": features},
            {"type": "FeatureCollection", "features": centroids})


class RenderMixin:
    """Expects on ``self``: ``name``, ``con``, ``layout``, ``_encoding`` plus the
    StorageMixin methods."""

    # A filter matching at most this many features in the viewport is rendered exactly from
    # the full-resolution parquet instead of the aggregated tiles (see get_data).
    FULL_RES_FALLBACK_MAX_ROWS = 20_000

    # Hard cap on features returned per viewport: get_data steps to a coarser tile until the
    # count is under this, so a dense viewport can never dump the whole raw dataset at the
    # browser (the crash/slowness cause). The dominant knob for render performance.
    RENDER_FEATURE_BUDGET = 75_000

    def _can_read_raw(self, bbox: Bbox | None) -> bool:
        """Whether reading full-resolution data for this viewport is affordable.

        Always True for local storage: the file is on disk and bbox-sorted, so even a
        whole-world read is bounded by the dataset. A source streaming full resolution
        from someone else's object store overrides this - there, an over-wide viewport
        means scanning hundreds of remote files, and the honest answer is to render
        nothing and ask the user to zoom in.
        """
        return True

    # ---- selection --------------------------------------------------------------------

    def table_to_fetch(self, zoom: int | float, bbox: Bbox | None = None) -> str:
        """A SQL sub-relation with real geom / centroid rebuilt from storage, for the
        drawn-polygon / click selection paths (which need actual geometry). The re-parse
        only happens for selections, not for every render.

        `bbox` narrows viewport-chosen storage the same way it does on a render; selections
        don't currently pass one, so such a source falls back to its configured extent.
        """
        path = self._parquet_for_zoom(zoom)
        return f"(SELECT {self._encoding.selection_projection} FROM {self._read_sql(path, bbox)})"

    def selection_sql(self):
        """The geometry SQL dialect this source's polygon/click selections run in
        (mapso/map/selection_sql.py): DuckDB's spatial extension."""
        from mapso.map.selection_sql import SpatialSelectionSQL

        return SpatialSelectionSQL()

    # ---- render plan ------------------------------------------------------------------

    def _budgeted_source(self, zoom, bbox: str, tile_filter: str, raw_filter: str,
                         budget: int | None = None):
        """
        Choose the render source (a parquet path) whose viewport feature count is within
        RENDER_FEATURE_BUDGET, from finest to coarsest starting at the zoom-matched
        resolution. Returns (path, is_raw). This is what actually bounds per-viewport cost:
        the zoom-matched tile is usually already under budget (one count), but a dense
        viewport steps to progressively coarser tiles rather than rendering raw.
        """
        if budget is None:
            budget = self.RENDER_FEATURE_BUDGET
        files = self.layout.parquet_files
        # candidates finest -> coarsest: raw first only when the zoom is past simplification
        # (and only when reading it here is affordable - see _can_read_raw)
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
        """
        Choose which parquet file a render at this zoom/viewport should read: the
        full-resolution selective-filter fallback first, then the feature-budget walk from
        the zoom-matched tile down to coarser tiles. Returns (path, is_raw); no relation is
        built here - pair with build_relation(). `budget` overrides RENDER_FEATURE_BUDGET
        (a vector tile has its own, smaller one).
        """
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

        # pick the finest source whose viewport count is within the feature budget, so a
        # dense viewport steps to a coarser tile instead of dumping raw at the browser
        return self._budgeted_source(zoom, bbox, filter_sql_string, full_res_filter_sql, budget)

    # ---- render relation --------------------------------------------------------------

    def _reaggregate_parts(self, weight_sql: str):
        """
        SELECT fragments to collapse the stored (bin x dimension x family) tile rows to one
        row per (bin x family) at render time, plus the weighted-count expression `nw`.
        Dimensions/passthrough collapse to a representative value; measures re-sum; the count
        conserves. When weight_sql != '1.0' the per-bucket time weight scales the counts /
        measure sums (making n_geoms_aggregated fractional) for a sub-bucket time selection.
        """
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
        """
        Build the render relation for a pre-chosen (path, is_raw) (from plan_render), as a
        lazy relation of GeoJSON-text features plus centroid coords. No count scans, so
        callers can rebuild for a different bbox cheaply.

        is_raw streams the stored rows directly (full-resolution data, or the
        selective-filter fallback); otherwise the (aggregated) tile is re-aggregated per
        (bin x geometry family): a count-weighted POINT for points, a union of the (already
        simplified) line/polygon geometries otherwise. `filter_sql_string` is applied to the
        aggregated tile and may be storage-specific (e.g. a bucketed-timestamp range widened
        to whole buckets - see render_filter_condition); `full_res_filter_sql` is the RAW
        condition for the raw path, defaulting to `filter_sql_string`.

        `geometry` picks the geometry column: "geojson" (default) a ``geometry`` GeoJSON-text
        column, what the GeoJSON render pushes; "geom" a real GEOMETRY ``geom`` column, for
        the vector-tile encoder (tiles.py).

        `labels` is for what the browser SHOWS (the tiles, the pushed GeoJSON): a bucketed
        timestamp on an aggregated tile comes back as its bucket's label ("2026",
        "2026-03") instead of the bucket's first instant (see time_bucket_labels). Data
        queries (the bounds selection) leave it off and keep real timestamps.
        """
        rel = self._build_relation(path, is_raw, bbox, filter_sql_string, weight_sql,
                                   full_res_filter_sql, geometry)
        return self.time_bucket_labels(rel, is_raw) if labels else rel

    def time_bucket_labels(self, rel: DuckDBPyRelation, is_raw: bool) -> DuckDBPyRelation:
        """`rel` with each bucketed timestamp column of an aggregated read replaced by its
        bucket's label at the bucket's granularity - "2026" for a year bucket - so a tooltip
        does not show a bucket START as if it were a feature's time. A full-resolution read
        keeps its real timestamps."""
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
            # the guard is applied HERE as well as in plan_render, because a source with no
            # aggregated tiles has no coarser fallback: _budgeted_source hands back the raw
            # path regardless, and without this an unaffordable viewport would scan it.
            # Rendering nothing is the right answer - the caller surfaces "zoom in".
            blocked = "" if self._can_read_raw(bbox) else " AND false"
            return self.con.sql(f"""
                SELECT {self._encoding.read_projection if geometry == "geojson"
                        else self._encoding.geom_projection}
                FROM {self._read_sql(path, bbox)}
                WHERE {bbox} {full_res_filter_sql}{blocked}
            """)

        # aggregated tile: re-aggregate per (bin x family), geometry chosen by family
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
        """
        A lazy relation of the features to render at this zoom/viewport, as GeoJSON text plus
        centroid coords. Three cases:

        1. Full-resolution zoom (or a selective filter) -> stream the ACTUAL features from the
           full-resolution parquet, bbox-pruned. The selective-filter case is the
           filter-ANY-column guarantee: when a filter matches few features in view, the real
           matching rows are rendered (exact for any column, incl. non-dimension ids), so a
           narrow filter still shows real data even zoomed out.
        2. Aggregated zoom -> re-aggregate the tile per (bin x geometry family): a
           count-weighted POINT for points, a union of the (already simplified) line/polygon
           geometries otherwise. The filter is applied first, so filtering a dimension is
           exact; a measure/passthrough filter is approximate on the aggregated tile (but the
           selective case in (1) catches the narrow filters where that would matter).

        `filter_sql_string` is applied to the aggregated tile and may be storage-specific
        (e.g. a bucketed-timestamp range widened to whole buckets - see
        render_filter_condition). `full_res_filter_sql` is the RAW condition applied to the
        full-resolution parquet (case 1); it defaults to `filter_sql_string` for callers that
        pass a raw condition, but Map passes the un-widened form so the fallback is exact.
        """
        bbox = self.bbox_sql(bounds_wkt)
        path, is_raw = self.plan_render(zoom, bbox, filter_sql_string, full_res_filter_sql)
        return self.build_relation(path, is_raw, bbox, filter_sql_string, weight_sql, full_res_filter_sql,
                                   labels=labels)

    def get_full_resolution_data(self, bounds_wkt: str, filter_sql_string: str = "") -> DuckDBPyRelation:
        """
        Every full-resolution feature in the viewport under a RAW filter condition, as a
        lazy relation with get_data's columns. Unlike get_data at a full-resolution zoom,
        there is no feature budget: get_data is a render, and a render of a dense viewport
        steps to a coarser tile - which a data query must not do silently (a bounds
        selection over the Netherlands' 4.6M road segments came back as 4k aggregated
        bins). The streaming guard of a remote source still applies (see build_relation).
        """
        bbox = self.bbox_sql(bounds_wkt)
        return self.build_relation(self.layout.parquet_files["full"], True, bbox,
                                   filter_sql_string, "1.0", filter_sql_string)

    # ---- GeoJSON ----------------------------------------------------------------------

    def set_geojson_data(self, data: DuckDBPyRelation):
        """Assemble GeoJSON FeatureCollections (features + centroids) from a relation carrying
        `geometry` text and centroid_lng/lat."""
        self.set_geojson_frame(data.pl())

    def set_geojson_frame(self, frame: pl.DataFrame):
        """Assemble GeoJSON FeatureCollections (features + centroids) from an already
        materialized frame (see set_geojson_data) - avoids a second materialization."""
        self.data_geojson, self.data_centroid_geojson = geojson_collections(frame)
        self.data_schema = frame.schema

    def _setup_render(self):
        initial_data = self.get_data(0, GLOBAL_MAP_BOUNDS_WKT, labels=True)
        if getattr(self, "render", "geojson") == "mvt":
            # vector tiles: the browser asks for each tile itself (tile_mvt), so there is
            # no whole-world GeoJSON to build, hold or push - only its schema
            self.data_schema = initial_data.limit(0).pl().schema
            self.snapshot_world_cache()
            self.maplibre_source = None
            self.maplibre_centroid_source = None
            return
        self.set_geojson_frame(initial_data.pl())
        # snapshot the initial (whole-world) dataset for cheap re-pushes when the map
        # returns to whole-world view (Map._push_world_cache): the coarsest-tile data is
        # zoom-independent, so it stays valid until the source's filters change.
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
        """
        On the aggregated tiles a bucketed-timestamp dimension is stored TRUNCATED to its
        granularity, so a raw range must be widened to whole buckets (otherwise a selection
        inside one bucket excludes that bucket's truncated value and nothing shows). The
        full-resolution table keeps the exact raw condition.
        """
        bucketed = self._bucketed_time_range(filter, zoom)
        if bucketed is None:
            return filter.to_sql_condition()
        gran, col, lo, hi = bucketed
        return f"({col} BETWEEN date_trunc('{gran}', {lo}) AND date_trunc('{gran}', {hi}))"

    def render_time_weight(self, filter, zoom) -> str:
        """
        Per-row weight in [0, 1] scaling a bucket's aggregated count for a sub-bucket time
        selection = overlap([ts, ts+gran), [lo, hi]) / bucket-length. Assumes data is spread
        evenly within a bucket (exact for uniform data, an estimate otherwise). "1.0" when it
        doesn't apply (non-time filter, or full-resolution where the raw range is exact).
        """
        bucketed = self._bucketed_time_range(filter, zoom)
        if bucketed is None:
            return "1.0"
        gran, col, lo, hi = bucketed
        nxt = f"({col} + INTERVAL '1 {gran}')"
        return (
            f"(greatest(0.0, epoch(least({nxt}, {hi})) - epoch(greatest({col}, {lo}))) "
            f"/ nullif(epoch({nxt}) - epoch({col}), 0))"
        )
