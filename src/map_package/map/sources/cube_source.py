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

    # ---- render ------------------------------------------------------------------

    def get_data(self, zoom, bounds_wkt: str, filter_sql_string: str = "") -> DuckDBPyRelation:
        table = self.table_to_fetch(zoom)

        # full-resolution table (zoomed in past simplification): real geometry, no re-agg
        if table == self.name:
            return super().get_data(zoom, bounds_wkt, filter_sql_string)

        # cube table: filter dimension rows, then re-aggregate per bin
        parts = []
        for d in self._dimensions:
            parts.append(f"arg_max({d}, n_geoms_aggregated) AS {d}")
        for p in self._passthrough:
            parts.append(f"arg_max({p}, n_geoms_aggregated) AS {p}")
        for m in self._measures:
            parts.append(f"SUM({m}_sum) AS {m}_sum")
            parts.append(f"SUM({m}_sum) / NULLIF(SUM(n_geoms_aggregated), 0) AS {m}")
        parts.append("CAST(SUM(n_geoms_aggregated) AS BIGINT) AS n_geoms_aggregated")

        LOGGER.debug("cube get_data (re-aggregate) from %s", table)
        return self.con.sql(f"""
            WITH agg AS (
                SELECT
                    {", ".join(parts)},
                    {_WEIGHTED_POINT} AS geom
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
