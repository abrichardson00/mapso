"""
Cube-aggregated zoom source (one variation of the zoom-generation approach).

Per-zoom tables are grouped by spatial bin AND the low-cardinality "dimension" columns,
rather than one lossy aggregate per bin. Keeping the filterable dimensions as group keys
means filtering an aggregated (zoomed-out) view stays correct: rendering filters the
dimension rows, then re-aggregates per bin.

Columns are auto-classified (overridable via `dimensions`):
  - dimension  : distinct-count <= threshold -> a GROUP BY key
  - measure    : numeric, higher cardinality  -> stored as `col` (mean) + `col_sum`
  - passthrough: everything else              -> a representative value

v1 geometry choice: aggregated levels represent each group as a single weighted-centroid
POINT (count-weighted). This conserves every feature (nothing is simplified away) and
keeps rendering uniform - a zoomed-out view shows points you can size by count. Real
polygons/lines still render at full resolution (zoomed in past the simplification
threshold). Higher-fidelity polygon simplification at coarse zoom is a separate variation
to benchmark later.
"""

from duckdb import DuckDBPyConnection, DuckDBPyRelation

from map_package.config import DUCKDB_NUMERIC_TYPES, DUCKDB_TIMESTAMP_TYPES
from map_package.map.config import ZOOM_SIMPLIFICATION_STEP
from map_package.map.sources.duckdb_source import DuckDBSource
from map_package.logs import LOGGER

# finest -> coarsest; a timestamp dimension is truncated to the finest granularity that
# keeps the bucket count within the cardinality budget, so time filtering an aggregated
# view is exact to that granularity
_TIME_GRANULARITIES = ("second", "minute", "hour", "day", "month", "year")

# geometry-derived / internal columns, never dimensions or measures
_RESERVED_COLUMNS = {"geom", "centroid", "area", "geom_type", "n_geoms_aggregated", "_id"}

# count-weighted centroid of a group's members, as a POINT
_WEIGHTED_POINT = (
    "ST_Point("
    "SUM(ST_X(ST_Centroid(geom)) * n_geoms_aggregated) / SUM(n_geoms_aggregated), "
    "SUM(ST_Y(ST_Centroid(geom)) * n_geoms_aggregated) / SUM(n_geoms_aggregated))"
)


class CubeSource(DuckDBSource):
    def __init__(
        self,
        name: str,
        con: DuckDBPyConnection,
        df,
        dimensions: list[str] = None,
        dimension_max_cardinality: int = 50,
        parse_dates: dict = None,
        simplification=None,
    ):
        # read by _generate_simplified_tables (called from the inherited __init__)
        self._dimensions_override = dimensions
        self._dimension_max_cardinality = dimension_max_cardinality
        self._dimensions: list[str] = []
        self._measures: list[str] = []
        self._passthrough: list[str] = []
        super().__init__(name, con, df, parse_dates=parse_dates, simplification=simplification)

    # ---- build -------------------------------------------------------------------

    # NOTE: a stable per-feature `_id` (for an exact high-cardinality-filter fallback to
    # the base table) is deferred - the cube covers the common cases, and adding _id
    # trips the inherited column scan, which probes zoom tables that don't carry it.

    def _choose_time_granularity(self, col: str) -> str:
        """Finest truncation whose distinct bucket count fits the cardinality budget."""
        for gran in _TIME_GRANULARITIES:
            n = self.con.sql(f"SELECT COUNT(DISTINCT date_trunc('{gran}', {col})) FROM {self.name}").fetchone()[0]
            if n <= self._dimension_max_cardinality:
                return gran
        return "year"

    def _classify_columns(self):
        described = self.con.sql(f"DESCRIBE {self.name}").pl()
        dims, measures, passthrough = [], [], []
        self._time_bucket: dict[str, str] = {}  # timestamp dim -> truncation granularity
        for row in described.iter_rows(named=True):
            col, dtype = row["column_name"], row["column_type"]
            if col in _RESERVED_COLUMNS:
                continue
            is_time = dtype in DUCKDB_TIMESTAMP_TYPES

            if self._dimensions_override is not None:
                if col in self._dimensions_override:
                    dims.append(col)
                    if is_time:
                        self._time_bucket[col] = self._choose_time_granularity(col)
                elif dtype in DUCKDB_NUMERIC_TYPES:
                    measures.append(col)
                else:
                    passthrough.append(col)
                continue

            # auto: timestamps become bucketed dimensions so time filtering stays exact
            if is_time:
                dims.append(col)
                self._time_bucket[col] = self._choose_time_granularity(col)
                continue

            n_distinct = self.con.sql(f"SELECT COUNT(DISTINCT {col}) FROM {self.name}").fetchone()[0]
            if n_distinct <= self._dimension_max_cardinality:
                dims.append(col)
            elif dtype in DUCKDB_NUMERIC_TYPES:
                measures.append(col)
            else:
                passthrough.append(col)

        self._dimensions, self._measures, self._passthrough = dims, measures, passthrough
        LOGGER.debug("cube dims=%s measures=%s passthrough=%s time_bucket=%s",
                     dims, measures, passthrough, self._time_bucket)

    def _group_measure_parts(self, from_base: bool) -> list[str]:
        """Aggregate fragments for measures/passthrough/count, shared by build steps.

        Base rows hold raw values and n_geoms_aggregated = 1; cascade rows hold the
        already-aggregated `_sum`/count, so the two cases differ only here.
        """
        parts = []
        for m in self._measures:
            if from_base:
                parts.append(f"SUM({m}) AS {m}_sum")
                parts.append(f"AVG({m}) AS {m}")
            else:
                parts.append(f"SUM({m}_sum) AS {m}_sum")
                parts.append(f"SUM({m}_sum) / NULLIF(SUM(n_geoms_aggregated), 0) AS {m}")
        for p in self._passthrough:
            parts.append(f"MODE({p}) AS {p}" if from_base else f"arg_max({p}, n_geoms_aggregated) AS {p}")
        # cast the SUM back to BIGINT: SUM(INT) is HUGEINT, which the base-vs-zoom column
        # scan reads as a decimal and chokes on.
        parts.append("CAST(SUM(n_geoms_aggregated) AS BIGINT) AS n_geoms_aggregated")
        return parts

    def _generate_simplified_tables(self):
        self._classify_columns()
        if self.max_zoom_simplified == 0:
            return

        zooms = [
            ZOOM_SIMPLIFICATION_STEP * i
            for i in range(
                self.min_zoom_simplified // ZOOM_SIMPLIFICATION_STEP,
                (self.max_zoom_simplified // ZOOM_SIMPLIFICATION_STEP) + 1,
            )
        ]

        for i in reversed(range(len(zooms))):
            zoom = zooms[i]
            if (i + 1) < len(zooms):
                source_table = f"zooms.{self.name}_{zooms[i + 1]}"
                from_base = False
            else:
                source_table = self.name
                from_base = True

            agg_bin_length = self._bin_length(zoom)
            group_keys = ", ".join(["lon_bin", "lat_bin"] + self._dimensions)
            select_parts = list(self._dimensions) + self._group_measure_parts(from_base)

            # drop columns we recompute below so SELECT * doesn't shadow them: the (finer)
            # bin columns when cascading, and any timestamp dimensions we re-bucket
            time_cols = list(self._time_bucket)
            exclude_list = ["centroid", "area", "geom_type"]
            if not from_base:
                exclude_list += ["lon_bin", "lat_bin"]
            exclude_list += time_cols
            exclude_cols = ", ".join(exclude_list)

            # truncate timestamp dimensions to their bucket granularity (idempotent when
            # cascading, since the source is already bucketed)
            bucketed = "".join(
                f"date_trunc('{self._time_bucket[c]}', {c}) AS {c}, " for c in time_cols
            )

            self.con.execute(f"""
                CREATE TABLE zooms.{self.name}_{zoom} AS (
                    WITH binned AS (
                        SELECT
                            * EXCLUDE ({exclude_cols}),
                            {bucketed}
                            CAST(ST_X(ST_Centroid(geom)) / {agg_bin_length} AS INTEGER) AS lon_bin,
                            CAST(ST_Y(ST_Centroid(geom)) / {agg_bin_length} AS INTEGER) AS lat_bin
                        FROM {source_table}
                        WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                    ),
                    grouped AS (
                        SELECT
                            lon_bin, lat_bin,
                            {", ".join(select_parts)},
                            {_WEIGHTED_POINT} AS geom
                        FROM binned
                        GROUP BY {group_keys}
                    )
                    SELECT
                        *,
                        geom AS centroid,
                        CAST(0.0 AS DOUBLE) AS area,
                        CAST(ST_GeometryType(geom) AS VARCHAR) AS geom_type
                    FROM grouped
                );
            """)
            self.con.execute(f"CREATE INDEX {self.name}_{zoom}_idx ON zooms.{self.name}_{zoom} USING RTREE (geom);")

    # ---- filtering ---------------------------------------------------------------

    def render_filter_condition(self, filter, zoom) -> str:
        """
        On the aggregated cube tables a bucketed-timestamp dimension is stored TRUNCATED to
        its granularity, so a raw range like [Jan 5, Jan 10] must be widened to whole
        buckets - otherwise a selection inside one bucket excludes that bucket's (earlier)
        truncated value and nothing shows. Truncating the bounds to the same granularity
        does this (ts is already the bucket start, so BETWEEN trunc(lo)..trunc(hi) is exact
        bucket-overlap). The full-resolution base table keeps the exact raw condition.
        """
        if (
            getattr(filter, "filter_type", None) == "range"
            and getattr(filter, "is_timestamp", False)
            and filter.column in self._time_bucket
            and not self._is_full_res(zoom)
        ):
            gran = self._time_bucket[filter.column]
            col = filter.column
            lo = filter._sql_literal(filter.range_lower)
            hi = filter._sql_literal(filter.range_upper)
            return f"({col} BETWEEN date_trunc('{gran}', {lo}) AND date_trunc('{gran}', {hi}))"
        return filter.to_sql_condition()

    def render_time_weight(self, filter, zoom) -> str:
        """
        Proportional allocation for a sub-bucket time selection on an aggregated view. Each
        bucket stores a count for its whole granularity; a selection covering only part of a
        bucket should contribute only that fraction, otherwise a 5-minute selection shows a
        whole month's aggregate. Returns a per-row SQL weight in [0, 1] = (overlap of the
        bucket [ts, ts+gran) with [lo, hi]) / (bucket length). Assumes data is spread evenly
        within a bucket (exact for uniform data, an estimate otherwise). "1.0" when it
        doesn't apply (non-time filter, or full-resolution where the raw range is exact).
        """
        if (
            getattr(filter, "filter_type", None) == "range"
            and getattr(filter, "is_timestamp", False)
            and filter.column in self._time_bucket
            and not self._is_full_res(zoom)
        ):
            gran = self._time_bucket[filter.column]
            col = filter.column
            lo = filter._sql_literal(filter.range_lower)
            hi = filter._sql_literal(filter.range_upper)
            nxt = f"({col} + INTERVAL '1 {gran}')"
            return (
                f"(greatest(0.0, epoch(least({nxt}, {hi})) - epoch(greatest({col}, {lo}))) "
                f"/ nullif(epoch({nxt}) - epoch({col}), 0))"
            )
        return "1.0"

    def _reaggregate_parts(self, weight_sql: str):
        """
        SELECT fragments to collapse cube rows to one-per-bin, and the weighted-count
        expression to use for the centroid. When weight_sql != '1.0' the per-bucket time
        weight scales the counts/measure sums (making n_geoms_aggregated fractional); the
        unweighted path keeps the exact integer count.
        """
        weighted = bool(weight_sql) and weight_sql != "1.0"
        nw = f"(n_geoms_aggregated * ({weight_sql}))" if weighted else "n_geoms_aggregated"

        parts = [f"arg_max({d}, n_geoms_aggregated) AS {d}" for d in self._dimensions]
        parts += [f"arg_max({p}, n_geoms_aggregated) AS {p}" for p in self._passthrough]
        for m in self._measures:
            parts.append(f"SUM({m}_sum * ({weight_sql})) AS {m}_sum" if weighted else f"SUM({m}_sum) AS {m}_sum")
            parts.append(f"SUM({m}_sum * ({weight_sql})) / NULLIF(SUM({nw}), 0) AS {m}"
                         if weighted else f"SUM({m}_sum) / NULLIF(SUM(n_geoms_aggregated), 0) AS {m}")
        parts.append(f"SUM({nw}) AS n_geoms_aggregated" if weighted
                     else "CAST(SUM(n_geoms_aggregated) AS BIGINT) AS n_geoms_aggregated")
        return parts, nw

    # ---- render ------------------------------------------------------------------

    def get_data(self, zoom, bounds_wkt: str, filter_sql_string: str = "", weight_sql: str = "1.0") -> DuckDBPyRelation:
        table = self.table_to_fetch(zoom)

        # full-resolution table (zoomed in past simplification): real geometry, no re-agg
        if table == self.name:
            return super().get_data(zoom, bounds_wkt, filter_sql_string, weight_sql)

        # cube table: filter dimension rows, then re-aggregate per bin (counts scaled by the
        # per-bucket time weight so a sub-bucket selection contributes only its fraction)
        parts, nw = self._reaggregate_parts(weight_sql)
        weighted_point = (
            f"ST_Point(SUM(ST_X(ST_Centroid(geom)) * {nw}) / SUM({nw}), "
            f"SUM(ST_Y(ST_Centroid(geom)) * {nw}) / SUM({nw}))"
        )

        LOGGER.debug("cube get_data (re-aggregate) from %s", table)
        return self.con.sql(f"""
            WITH agg AS (
                SELECT
                    {", ".join(parts)},
                    {weighted_point} AS geom
                FROM {table}
                WHERE ST_Intersects(geom, ST_GeomFromText('{bounds_wkt}'))
                {filter_sql_string}
                GROUP BY lon_bin, lat_bin
            )
            SELECT
                * EXCLUDE geom,
                ST_AsGeoJSON(geom) AS geometry,
                CAST(0.0 AS DOUBLE) AS area,
                CAST(ST_GeometryType(geom) AS VARCHAR) AS geom_type,
                ST_X(geom) AS centroid_lng,
                ST_Y(geom) AS centroid_lat
            FROM agg
        """)
