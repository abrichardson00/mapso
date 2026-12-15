"""
Partitioning for add_data: validating partition columns, and suggesting some when an
input is too big to build in one go. Both are SQL over the input relation.

Each partition is built on its own into ``{parquet_dir}/{name}/{col}={value}/``. Partition
columns must be null-free, low-cardinality (they are forced to be dimensions, so tile
groups never collide across partitions) and path-safe.
"""

from __future__ import annotations

import datetime as _dt

from duckdb import DuckDBPyConnection

# break the {col}={value} dirs or their globs; a '=' makes hive drop the column silently
UNSAFE_VALUE_CHARS = set('/\\*?"<>|=\'[]')

DEFAULT_MAX_PARTITIONS = 4096  # cap on the number of partition directories


def _q(col: str) -> str:
    return '"' + col.replace('"', '""') + '"'


def sql_literal(value) -> str:
    """A Python value as a SQL literal."""
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, _dt.datetime):
        return f"TIMESTAMP '{value.isoformat(sep=' ')}'"
    if isinstance(value, _dt.date):
        return f"DATE '{value.isoformat()}'"
    return "'" + str(value).replace("'", "''") + "'"


def partition_where(spec: dict) -> str:
    """The WHERE clause selecting one partition's rows from the input relation."""
    return "WHERE " + " AND ".join(f"{_q(c)} = {sql_literal(v)}" for c, v in spec.items())


def _relation(data, con: DuckDBPyConnection | None):
    """(con, from_sql) for a FROM fragment on `con`, or any input on a private connection."""
    if isinstance(data, str) and con is not None:
        return con, data
    from mapso.map.helpers import ensure_spatial, spatial_duckdb_connect
    from mapso.map.inputs import resolve
    con = ensure_spatial(con or spatial_duckdb_connect())
    return con, resolve(data, con).from_sql(con)


def validate_partitions(
    data,
    partitions: list[str],
    max_cardinality: int,
    reserved: set[str],
    max_partitions: int = DEFAULT_MAX_PARTITIONS,
    con: DuckDBPyConnection | None = None,
) -> list[dict]:
    """
    Validate the partition columns and return the existing (col -> value) combinations,
    sorted. Raises ValueError on the first violation.

    `data` is a FROM fragment on `con`, or any add_data input.
    """
    con, from_sql = _relation(data, con)
    columns = [r[0] for r in con.sql(f"DESCRIBE SELECT * FROM {from_sql}").fetchall()]

    if len(set(partitions)) != len(partitions):
        raise ValueError(f"duplicate partition columns: {partitions}")
    for c in partitions:
        if c not in columns:
            raise ValueError(f"partition column {c!r} is not a column of the input")
        if c in reserved:
            raise ValueError(
                f"partition column {c!r} is a reserved/derived column and can't be partitioned on"
            )
        n_null, n = con.sql(
            f"SELECT COUNT(*) FILTER (WHERE {_q(c)} IS NULL), COUNT(DISTINCT {_q(c)}) FROM {from_sql}"
        ).fetchone()
        if n_null:
            raise ValueError(
                f"partition column {c!r} contains {n_null:,} null value(s); partition columns "
                f"must be non-null - null-fill the column before partitioning on it"
            )
        if n > max_cardinality:
            raise ValueError(
                f"partition column {c!r} has {n:,} distinct values; at most {max_cardinality} "
                f"are allowed (partition columns become filter dimensions, so they must be "
                f"low-cardinality)"
            )
        for (v,) in con.sql(f"SELECT DISTINCT {_q(c)} FROM {from_sql}").fetchall():
            s = str(v)
            bad = sorted({ch for ch in s if ch in UNSAFE_VALUE_CHARS})
            if not s or bad:
                raise ValueError(
                    f"partition value {v!r} in column {c!r} is not safe for the "
                    f"{{col}}={{value}} partition directories"
                    + (f" (offending characters: {''.join(bad)})" if bad else " (empty value)")
                )

    keys = ", ".join(_q(c) for c in partitions)
    rows = con.sql(f"SELECT DISTINCT {keys} FROM {from_sql} ORDER BY {keys}").fetchall()
    specs = [dict(zip(partitions, row, strict=True)) for row in rows]
    if not specs:
        raise ValueError("the input is empty - nothing to partition")
    if len(specs) > max_partitions:
        raise ValueError(
            f"partitioning on {partitions} yields {len(specs):,} partitions; at most "
            f"{max_partitions:,} are allowed (use fewer or lower-cardinality columns)"
        )
    return specs


def suggest_partition_columns(
    data,
    max_cardinality: int = 50,
    sample_size: int = 250_000,
    max_suggestions: int = 3,
    con: DuckDBPyConnection | None = None,
    exclude: frozenset[str] | set[str] = frozenset(),
) -> list[str]:
    """
    Up to `max_suggestions` balanced, low-cardinality, null-free columns, best first.

    A sample screens cardinality, then the promising columns are measured exactly.
    `exclude` names the geometry columns. `data` is a FROM fragment on `con`, or any
    add_data input.
    """
    con, from_sql = _relation(data, con)
    total = con.sql(f"SELECT COUNT(*) FROM {from_sql}").fetchone()[0]
    if total == 0:
        return []
    schema = con.sql(f"DESCRIBE SELECT * FROM {from_sql}").fetchall()
    candidates = [r[0] for r in schema if r[0] not in exclude
                  and not r[1].upper().startswith(("GEOMETRY", "BLOB", "STRUCT", "LIST", "MAP"))]
    if not candidates:
        return []

    # stage 1: approximate distinct counts over a sample, all columns in one scan
    sample = (f"USING SAMPLE reservoir({sample_size} ROWS) REPEATABLE (42)"
              if total > sample_size else "")
    approx = con.sql(
        "SELECT " + ", ".join(f"COUNT(DISTINCT {_q(c)})" for c in candidates)
        + f" FROM {from_sql} {sample}"
    ).fetchone()
    # a sample only undercounts distinct values, so this screen is safe
    prelim = [c for c, n in zip(candidates, approx, strict=True)
              if 2 <= n <= 3 * max_cardinality]
    if not prelim:
        return []

    # stage 2: exact distinct count, null count and largest-value share
    scored = []
    for c in prelim:
        n_null, n = con.sql(
            f"SELECT COUNT(*) FILTER (WHERE {_q(c)} IS NULL), COUNT(DISTINCT {_q(c)}) FROM {from_sql}"
        ).fetchone()
        if n_null or not (2 <= n <= max_cardinality):
            continue
        top = con.sql(
            f"SELECT COUNT(*) AS n FROM {from_sql} GROUP BY {_q(c)} ORDER BY n DESC LIMIT 1"
        ).fetchone()[0]
        max_share = top / total
        if max_share > 0.8:
            continue  # one value dominates: partitioning barely splits the work
        scored.append((1.0 - max_share, -n, c))
    scored.sort(reverse=True)
    return [c for _, _, c in scored[:max_suggestions]]
