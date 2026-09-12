"""
DuckDB compute backend: the engine-specific stages of the simplification pipeline,
executed as DuckDB (spatial extension) SQL on the shared in-memory connection:

- `scan_stats`: the one-time sampled scan feeding a SimplificationPolicy its DatasetStats
- `densest_bin`: the clustering probe (max features in any lon/lat grid cell)
- `build_zoom_tables`: the per-zoom cascaded simplification, filling the shared `zooms`
  schema with one table per zoom level (the source spills those to parquet afterwards)

The SQL here uses only ST_* spatial functions plus plain SQL aggregates, so a backend on
a different engine (e.g. Spark SQL + Sedona, which exposes essentially the same geometry
functions) can implement the same SimplificationBackend interface.
"""

import time

from duckdb import DuckDBPyConnection

from mapso.config import ZOOM_SIMPLIFICATION_STEP
from mapso.logs import LOGGER
from mapso.simplification.backends import SimplificationBackend
from mapso.simplification.base import DatasetStats, ZoomPlan

__all__ = ["DuckDBBackend"]


def _family_expr(geom_type_col: str = "geom_type") -> str:
    """SQL mapping a duckdb geometry-type string to a coarse family used for grouping and
    for picking the per-group geometry reducer."""
    return f"""CASE
        WHEN {geom_type_col} IN ('POINT', 'MULTIPOINT') THEN 'POINT'
        WHEN {geom_type_col} IN ('LINESTRING', 'MULTILINESTRING') THEN 'LINE'
        WHEN {geom_type_col} IN ('POLYGON', 'MULTIPOLYGON') THEN 'POLYGON'
        ELSE 'OTHER'
    END"""


def _group_measure_parts(measures: list[str], passthrough: list[str], from_base: bool) -> list[str]:
    """Aggregate fragments for measures / passthrough / count.

    Base rows hold raw values and n_geoms_aggregated = 1; cascade rows hold the
    already-aggregated `_sum` / count, so the two cases differ only here.
    """
    parts = []
    for m in measures:
        if from_base:
            parts.append(f"SUM({m}) AS {m}_sum")
            parts.append(f"AVG({m}) AS {m}")
        else:
            parts.append(f"SUM({m}_sum) AS {m}_sum")
            parts.append(f"SUM({m}_sum) / NULLIF(SUM(n_geoms_aggregated), 0) AS {m}")
    for p in passthrough:
        parts.append(f"MODE({p}) AS {p}" if from_base else f"arg_max({p}, n_geoms_aggregated) AS {p}")
    # cast the SUM back to BIGINT: SUM(INT) is HUGEINT, which the column scan reads as a
    # decimal and chokes on.
    parts.append("CAST(SUM(n_geoms_aggregated) AS BIGINT) AS n_geoms_aggregated")
    return parts


class DuckDBBackend(SimplificationBackend):
    """The spatial-compute stages, executed as DuckDB SQL on the shared in-memory con."""

    def __init__(self, con: DuckDBPyConnection):
        self.con = con

    def scan_stats(self, name: str) -> DatasetStats:
        t = time.perf_counter()
        result = self.con.sql(f"""
            WITH sampled AS (
                SELECT geom FROM {name} WHERE geom IS NOT NULL USING SAMPLE 10000 ROWS
            )
            SELECT
                PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY ST_NPoints(geom))  AS median_points_per_geom,
                ST_XMax(ST_Extent_Agg(geom)) - ST_XMin(ST_Extent_Agg(geom))   AS extent_x,
                ST_YMax(ST_Extent_Agg(geom)) - ST_YMin(ST_Extent_Agg(geom))   AS extent_y
            FROM sampled
        """).fetchone()
        LOGGER.debug("%s: sampled scan %.3fs", name, time.perf_counter() - t)
        median_points, extent_x, extent_y = result

        t = time.perf_counter()
        total_vertices = (
            self.con.sql(f"SELECT SUM(ST_NPoints(geom)) FROM {name} WHERE geom IS NOT NULL").fetchone()[0] or 0
        )
        LOGGER.debug("%s: total-vertex scan %.3fs (%s vertices)", name, time.perf_counter() - t, f"{total_vertices:,}")

        median_points = median_points or 1.0
        extent_x = extent_x or 1.0
        extent_y = extent_y or 1.0
        feature_count = self.con.sql(f"SELECT COUNT(*) FROM {name}").fetchone()[0]
        return DatasetStats(
            feature_count=feature_count,
            extent_x=extent_x,
            extent_y=extent_y,
            is_point_like=median_points < 2.0,
            median_points=median_points,
            total_vertices=total_vertices,
        )

    def densest_bin(self, name: str, bin_length: float) -> int:
        return self.con.sql(f"""
            SELECT MAX(cnt) FROM (
                SELECT COUNT(*) AS cnt FROM {name}
                WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                GROUP BY CAST(ST_X(centroid) / {bin_length} AS INTEGER),
                         CAST(ST_Y(centroid) / {bin_length} AS INTEGER)
            )
        """).fetchone()[0] or 0

    def build_zoom_tables(
        self,
        name: str,
        plan: ZoomPlan,
        dimensions: list[str],
        measures: list[str],
        passthrough: list[str],
        time_buckets: dict,
    ) -> None:
        if plan.max_zoom == 0:
            return

        zooms = [
            ZOOM_SIMPLIFICATION_STEP * i
            for i in range(
                plan.min_zoom // ZOOM_SIMPLIFICATION_STEP,
                (plan.max_zoom // ZOOM_SIMPLIFICATION_STEP) + 1,
            )
        ]

        for i in reversed(range(len(zooms))):
            zoom = zooms[i]
            if (i + 1) < len(zooms):
                source_table = f"zooms.{name}_{zooms[i + 1]}"
                from_base = False
            else:
                source_table = name
                from_base = True

            binlen = plan.bin_length(zoom)
            tol = plan.simplify_tolerance(zoom)

            time_cols = list(time_buckets)
            # columns we recompute below, so `* EXCLUDE` doesn't shadow them
            exclude = ["area", "geom_type"] + time_cols
            if not from_base:
                exclude += ["lon_bin", "lat_bin", "geom_family"]
            exclude_sql = ", ".join(exclude)

            bucketed = "".join(f"date_trunc('{time_buckets[c]}', {c}) AS {c}, " for c in time_cols)

            group_keys = ", ".join(["lon_bin", "lat_bin", "geom_family"] + dimensions)
            select_parts = list(dimensions) + _group_measure_parts(measures, passthrough, from_base)

            t = time.perf_counter()
            self.con.execute(f"""
                CREATE TABLE zooms.{name}_{zoom} AS (
                    WITH binned AS (
                        SELECT
                            * EXCLUDE ({exclude_sql}),
                            {bucketed}
                            {_family_expr('geom_type')} AS geom_family,
                            CAST(ST_X(centroid) / {binlen} AS INTEGER) AS lon_bin,
                            CAST(ST_Y(centroid) / {binlen} AS INTEGER) AS lat_bin
                        FROM {source_table}
                        WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                    ),
                    grouped AS (
                        SELECT
                            lon_bin, lat_bin, geom_family,
                            {", ".join(select_parts)},
                            ST_Union_Agg(geom) AS _union,
                            ST_Point(
                                SUM(ST_X(centroid) * n_geoms_aggregated) / NULLIF(SUM(n_geoms_aggregated), 0),
                                SUM(ST_Y(centroid) * n_geoms_aggregated) / NULLIF(SUM(n_geoms_aggregated), 0)
                            ) AS _wpoint
                        FROM binned
                        GROUP BY {group_keys}
                    ),
                    simplified AS (
                        SELECT *, ST_Simplify(_union, {tol}) AS _simp FROM grouped
                    ),
                    final AS (
                        SELECT
                            * EXCLUDE (_union, _wpoint, _simp),
                            CASE geom_family
                                WHEN 'POINT' THEN _wpoint
                                -- keep the real (unsimplified) union when simplification
                                -- collapses it; NOT ST_Envelope, whose bounding box of a
                                -- scattered / antimeridian-crossing union becomes a giant
                                -- rectangle (the big-box aggregation artifact). A collapsed
                                -- union is sub-tolerance, so keeping it raw is cheap.
                                WHEN 'POLYGON' THEN CASE WHEN _simp IS NULL OR ST_IsEmpty(_simp)
                                                         THEN _union ELSE _simp END
                                WHEN 'LINE'    THEN CASE WHEN _simp IS NULL OR ST_IsEmpty(_simp)
                                                         THEN _union ELSE _simp END
                                ELSE _union
                            END AS geom
                        FROM simplified
                    )
                    SELECT
                        * EXCLUDE geom,
                        geom,
                        ST_Centroid(geom) AS centroid,
                        CASE WHEN geom_family = 'POINT' THEN 0.0 ELSE ST_Area_Spheroid(geom) END AS area,
                        CAST(ST_GeometryType(geom) AS VARCHAR) AS geom_type
                    FROM final
                    WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                );""")
            n = self.con.sql(f"SELECT COUNT(*) FROM zooms.{name}_{zoom}").fetchone()[0]
            self.con.execute(f"CREATE INDEX {name}_{zoom}_idx ON zooms.{name}_{zoom} USING RTREE (geom);")
            LOGGER.info(
                "%s:   zooms.%s_%s built %.3fs (%s rows, from %s)",
                name,
                name,
                zoom,
                time.perf_counter() - t,
                f"{n:,}",
                "base table" if from_base else f"zooms.{name}_{zooms[i + 1]}",
            )
