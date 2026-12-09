"""
DuckDB compute backend: the engine-specific stages of the simplification pipeline,
executed as DuckDB (spatial extension) SQL on the shared in-memory connection:

- `scan_stats`: the one-time sampled scan feeding a SimplificationPolicy its DatasetStats
- `densest_bin`: the clustering probe (max features in any cell of the per-family
  placement grid: points by centroid, lines/polygons by bbox center)
- `build_zoom_tables`: the per-zoom cascaded simplification, filling the shared `zooms`
  schema with one table per zoom level (the source spills those to parquet afterwards).
  Features bin on per-family grids (points on the point scale, lines/polygons on their
  own, usually coarser scale), so `lon_bin`/`lat_bin` are family-local grid indices

The SQL here uses only ST_* spatial functions plus plain SQL aggregates, so a backend on
a different engine (e.g. Spark SQL + Sedona, which exposes essentially the same geometry
functions) can implement the same SimplificationBackend interface.
"""

import time

from duckdb import DuckDBPyConnection

from mapso.config import ZOOM_SIMPLIFICATION_STEP
from mapso.logs import LOGGER
from mapso.simplification.backends import SimplificationBackend
from mapso.simplification.base import FAMILIES, DatasetStats, ZoomPlan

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


def _placement_exprs() -> tuple[str, str]:
    """SQL (x, y) placement coordinates for bin assignment: points keep the centroid
    (unchanged behaviour - a point's bbox center is the point itself), other families use
    the bbox center, which always lies inside the feature's extent (a centroid can fall
    outside its own geometry, e.g. in a horseshoe polygon's opening or a hole)."""
    fam = _family_expr("geom_type")
    return (
        f"CASE WHEN {fam} = 'POINT' THEN ST_X(centroid) ELSE (ST_XMin(geom) + ST_XMax(geom)) / 2 END",
        f"CASE WHEN {fam} = 'POINT' THEN ST_Y(centroid) ELSE (ST_YMin(geom) + ST_YMax(geom)) / 2 END",
    )


def _bin_divisor_expr(bin_lengths: dict[str, float]) -> str:
    """SQL CASE mapping a row's geom_family to its bin length (degrees) - the per-family
    bin grids. `bin_lengths` must cover every family (see FAMILIES)."""
    cases = " ".join(f"WHEN '{f}' THEN {b}" for f, b in bin_lengths.items())
    return f"CASE geom_family {cases} ELSE {bin_lengths['OTHER']} END"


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
        from mapso.map.helpers import ensure_spatial  # (here: helpers imports mapso.map)
        self.con = ensure_spatial(con)  # every stage is ST_*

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

    def densest_bin(self, name: str, bin_lengths: dict[str, float]) -> int:
        """Max features in any cell of the per-family placement grid (same placement and
        grid as build_zoom_tables, so the probe measures the tiles' actual occupancy)."""
        place_x, place_y = _placement_exprs()
        divisor = _bin_divisor_expr(bin_lengths)
        return self.con.sql(f"""
            SELECT MAX(cnt) FROM (
                SELECT COUNT(*) AS cnt FROM (
                    SELECT
                        geom_family,
                        CAST({place_x} / {divisor} AS INTEGER) AS bin_x,
                        CAST({place_y} / {divisor} AS INTEGER) AS bin_y
                    FROM (
                        SELECT geom, centroid, geom_type,
                               {_family_expr('geom_type')} AS geom_family
                        FROM {name}
                        WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                    ) placed
                ) binned
                GROUP BY geom_family, bin_x, bin_y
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

        base_types = {col: str(typ) for col, typ, *_ in self.con.sql(f"DESCRIBE {name}").fetchall()}

        for i in reversed(range(len(zooms))):
            zoom = zooms[i]
            if (i + 1) < len(zooms):
                source_table = f"zooms.{name}_{zooms[i + 1]}"
                from_base = False
            else:
                source_table = name
                from_base = True

            # per-family bin grids: points on the point scale, lines/polygons on theirs
            bin_lengths = {f: plan.bin_length(zoom, f) for f in FAMILIES}
            tol = plan.simplify_tolerance(zoom)

            time_cols = list(time_buckets)
            # columns we recompute below, so `* EXCLUDE` doesn't shadow them
            exclude = ["area", "geom_type"] + time_cols
            if not from_base:
                exclude += ["lon_bin", "lat_bin", "geom_family"]
            exclude_sql = ", ".join(exclude)

            # date_trunc() returns a TIMESTAMP even for a DATE: cast those back, so a column
            # keeps ONE type across full.parquet and every tile (stats compare the two in
            # Python, and date vs datetime doesn't compare). Lossless - DATE buckets are
            # day-or-coarser.
            bucketed = "".join(
                f"CAST(date_trunc('{time_buckets[c]}', {c}) AS DATE) AS {c}, "
                if base_types.get(c) == "DATE"
                else f"date_trunc('{time_buckets[c]}', {c}) AS {c}, "
                for c in time_cols
            )

            group_keys = ", ".join(["lon_bin", "lat_bin", "geom_family"] + dimensions)
            select_parts = list(dimensions) + _group_measure_parts(measures, passthrough, from_base)

            # POINT groups are drawn as the count-weighted point (_wpoint) and never need a
            # union, so they are grouped in a SEPARATE branch without ST_Union_Agg (exact,
            # because geom_family is a group key). Merely having the aggregate in the SELECT
            # costs every group a union state - points filtered out of it included - and on
            # a dense point source that is the whole build's memory: 13M points made the
            # first zoom level blow past 8 GB, and at 3M points the union column alone added
            # ~1.4 GB (4.2 GB vs 2.8 GB peak). Those states come from GEOS, outside DuckDB's
            # buffer manager, so memory_limit can't cap them and they can't spill to disk.
            #
            # Optional per-group detail budget (lines/polygons only): just the N largest
            # members (ST_Length for lines, ST_Area for polygons) join the DRAWN union.
            # Counts and measures still aggregate over every member (no FILTER on them), so
            # feature conservation, exact filtering and density encoding stay exact.
            #
            # Above the base level a member is a whole group of the level below - one
            # multi-part union - so ranking members alone bounds nothing: every part of every
            # kept union would be redrawn, and a dense line network kept millions of sub-pixel
            # parts all the way up (Overture roads: z4 had 5.9M parts, 12M vertices, 10 MB
            # tiles). There each member is also trimmed to its N largest PARTS, so a drawn
            # group holds at most N x N parts at any level.
            top_n = plan.max_features_per_bin
            if top_n:
                def size(g):
                    return f"CASE WHEN geom_family = 'POLYGON' THEN ST_Area({g}) ELSE ST_Length({g}) END"
                if from_base:
                    trimmed = "geom"
                else:
                    largest_parts = (
                        f"list_slice(list_sort(list_transform(ST_Dump(geom), "
                        f"d -> {{'k': -{size('d.geom')}, 'g': d.geom}})), 1, {top_n})"
                    )
                    trimmed = (f"CASE WHEN ST_NumGeometries(geom) > {top_n} "
                               f"THEN ST_Collect(list_transform({largest_parts}, s -> s.g)) "
                               f"ELSE geom END")
                ranked_cte = f"""
                    ranked AS (
                        SELECT * REPLACE ({trimmed} AS geom),
                               ROW_NUMBER() OVER (
                                   PARTITION BY {group_keys}
                                   ORDER BY {size('geom')} DESC
                               ) AS _rank
                        FROM binned
                        WHERE geom_family <> 'POINT'
                    ),
                """
                union_expr = f"ST_Union_Agg(geom) FILTER (WHERE _rank <= {top_n})"
                shaped_from = "ranked"
            else:
                ranked_cte = ""
                union_expr = "ST_Union_Agg(geom)"
                shaped_from = "binned WHERE geom_family <> 'POINT'"

            common_select = f"""lon_bin, lat_bin, geom_family,
                            {", ".join(select_parts)},"""
            wpoint = """ST_Point(
                                SUM(ST_X(centroid) * n_geoms_aggregated) / NULLIF(SUM(n_geoms_aggregated), 0),
                                SUM(ST_Y(centroid) * n_geoms_aggregated) / NULLIF(SUM(n_geoms_aggregated), 0)
                            ) AS _wpoint"""
            grouped_sql = f"""
                        SELECT {common_select}
                            NULL::GEOMETRY AS _union,
                            {wpoint}
                        FROM binned WHERE geom_family = 'POINT'
                        GROUP BY {group_keys}
                        UNION ALL BY NAME
                        SELECT {common_select}
                            {union_expr} AS _union,
                            {wpoint}
                        FROM {shaped_from}
                        GROUP BY {group_keys}"""

            place_x, place_y = _placement_exprs()
            divisor = _bin_divisor_expr(bin_lengths)

            t = time.perf_counter()
            self.con.execute(f"""
                CREATE TABLE zooms.{name}_{zoom} AS (
                    WITH binned AS (
                        SELECT
                            * EXCLUDE ({exclude_sql}),
                            {bucketed}
                            {_family_expr('geom_type')} AS geom_family,
                            CAST({place_x} / {divisor} AS INTEGER) AS lon_bin,
                            CAST({place_y} / {divisor} AS INTEGER) AS lat_bin
                        FROM {source_table}
                        WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                    ),
                    {ranked_cte}
                    grouped AS ({grouped_sql}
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
