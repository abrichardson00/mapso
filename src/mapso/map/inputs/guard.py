"""
The big-input guard, as SQL over the input relation. Two limits, two failure modes:

- ``max_input_gb`` guards the BUILD: it materialises the data into an in-memory DuckDB
  table plus a per-zoom cascade, so an input well above available RAM can take the whole
  environment down. With partitions the build processes one partition at a time, so the
  LARGEST partition (not the total) is what's measured.
- ``max_input_vertices`` guards the BROWSER: line/polygon vertices are what make the
  rendered GeoJSON large (the whole dataset is rendered at coarsest zoom on load), and
  tens of MB of JSON can OOM the browser from a small input. Measured over the WHOLE input
  (partitioning doesn't shrink the rendered payload); POINT rows don't count. Counted with
  ``ST_NPoints`` on a reservoir sample and scaled, so it costs a fraction of the build's
  own geometry parse.

Either limit tripping raises unless overridden.
"""

from __future__ import annotations

from duckdb import DuckDBPyConnection

from mapso.logs import LOGGER
from mapso.map.inputs.base import DataInput
from mapso.map.inputs.geometry import GeometrySpec
from mapso.map.partitions import suggest_partition_columns

VERTEX_SAMPLE_ROWS = 200_000


def estimate_non_point_vertices(con: DuckDBPyConnection, from_sql: str, geom_expr: str,
                                total_rows: int, sample_rows: int = VERTEX_SAMPLE_ROWS) -> int:
    """Total line/polygon vertices in the relation; exact for small inputs, a scaled
    reservoir sample above `sample_rows`."""
    if total_rows == 0:
        return 0
    from mapso.map.helpers import ensure_spatial  # (here: helpers imports mapso.map)
    ensure_spatial(con)
    sample = ""
    if total_rows > sample_rows:
        sample = f"USING SAMPLE reservoir({sample_rows} ROWS) REPEATABLE (42)"
    n, verts = con.sql(f"""
        WITH s AS (SELECT {geom_expr} AS g FROM {from_sql} {sample})
        SELECT COUNT(*),
               SUM(ST_NPoints(g)) FILTER (WHERE ST_GeometryType(g) NOT IN ('POINT', 'MULTIPOINT'))
        FROM s
    """).fetchone()
    verts = int(verts or 0)
    if not sample or n == 0:
        return verts
    return int(verts * total_rows / n)


def check_input_size(con: DuckDBPyConnection, name: str, data: DataInput, geometry: GeometrySpec,
                     partitions: list[str] | None, max_cardinality: int,
                     max_input_gb: float | None, max_input_vertices: int | None,
                     override: bool) -> None:
    if max_input_gb is None and max_input_vertices is None:
        return
    from_sql = data.from_sql(con)
    rows, est_bytes = data.size_estimate(con)
    violations = []

    if max_input_gb is not None:
        largest_rows = None
        if partitions and rows:
            keys = ", ".join('"' + c + '"' for c in partitions)
            largest_rows = con.sql(
                f"SELECT MAX(n) FROM (SELECT COUNT(*) AS n FROM {from_sql} GROUP BY {keys})"
            ).fetchone()[0]
            est_bytes = est_bytes * largest_rows / rows
        if est_bytes > max_input_gb * 1e9:
            scope = (f"largest partition {largest_rows:,} rows" if partitions else f"{rows:,} rows")
            violations.append(
                f"  - estimated size ~{est_bytes / 1e9:.1f} GB ({scope}) exceeds the "
                f"{max_input_gb:g} GB limit (max_input_gb)"
            )

    if max_input_vertices is not None:
        est_vertices = estimate_non_point_vertices(con, from_sql, geometry.expr, rows)
        if est_vertices > max_input_vertices:
            violations.append(
                f"  - estimated {est_vertices:,} line/polygon vertices exceeds the "
                f"{max_input_vertices:,} limit (max_input_vertices)"
            )

    if not violations:
        return

    if override:
        LOGGER.info("add_data %r: input exceeds the big-input guard (%s); building anyway "
                    "(override_big_data_warning)", name, "; ".join(v.strip() for v in violations))
        return

    suggestions = suggest_partition_columns(from_sql, max_cardinality, con=con,
                                            exclude=set(geometry.columns))
    LOGGER.info("add_data %r: input exceeds the big-input guard (%s); refusing to build "
                "(suggested partitions: %s)", name, "; ".join(v.strip() for v in violations),
                suggestions)
    options = []
    if any("max_input_gb" in v for v in violations):
        options.append(
            f"  - partition the build (each partition is built separately, bounding "
            f"build memory):\n      add_data({name!r}, data, partitions={suggestions!r})"
            if suggestions else
            "  - partition the build on a low-cardinality column (bounds build memory "
            "to the largest partition)"
        )
    if any("max_input_vertices" in v for v in violations):
        options.append(
            f"  - subset or simplify the data first (partitioning does NOT shrink the "
            f"rendered payload - the whole dataset is drawn at coarsest zoom on load), "
            f"e.g. add_data({name!r}, df.sample(100_000))"
        )
    options.append(
        f"  - proceed at your own risk: add_data({name!r}, data, override_big_data_warning=True)"
    )
    raise ValueError(
        f"add_data({name!r}): input is too large to build/render safely.\n"
        + "\n".join(violations) + "\n"
        "The size limit guards the build (an in-memory DuckDB table plus a per-zoom "
        "simplification cascade, which can exhaust memory and crash the "
        "kernel/environment); the vertex limit guards the browser (line/polygon "
        "vertices are what make the pushed GeoJSON large, and tens of MB of it can "
        "run the browser out of memory).\n"
        "Options:\n"
        + "\n".join(options)
    )
