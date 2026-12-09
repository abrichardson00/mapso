"""
Partitioning support for add_data: validation of user-provided partition columns, plus a
lightweight scan that SUGGESTS good partition columns when the input is too big to build
in one go. Both run as SQL over the input relation, so they work for any input kind (a
frame, a file, a query) without materialising it.

Partition columns split the build: the dataset is filtered down to one partition at a
time, each partition runs through the simplification pipeline separately, and is written
to its own hive-style directory:

    {parquet_dir}/{name}/{col1}={v1}/{col2}={v2}/full.parquet
    {parquet_dir}/{name}/{col1}={v1}/{col2}={v2}/z4.parquet
    ...

The partition columns are NOT written into the files (hive convention - they live in the
directory names). Reads union the directories with DuckDB hive partitioning, which
restores the columns from the paths and prunes to the directories matching a filter on a
partition column, so a selective filter on one reads only that partition's parquet.

Constraints (v1):
- a partition column must be NULL-free (null-fill the column first);
- at most `dimension_max_cardinality` distinct values - partition columns are forced to
  be cube dimensions, which is what keeps tile groups from colliding across partitions
  (a plain union of the partition files then equals the unpartitioned build);
- values must be path-safe: no / \\ * ? " < > | = ' [ ] and no empty values (the
  {col}={value} directory layout and the hive key=value parse can't represent them);
- the total number of partitions (product of distinct values) is capped.
"""

from __future__ import annotations

import datetime as _dt

from duckdb import DuckDBPyConnection

# characters that would break the {col}={value} directory layout or the glob reads of it:
# path separators, glob metacharacters, quote/SQL breakage, and '=' (hive splits key=value
# on it, so a value containing '=' makes the column silently disappear)
UNSAFE_VALUE_CHARS = set('/\\*?"<>|=\'[]')

# cap on the total number of partition directories (product of distinct values)
DEFAULT_MAX_PARTITIONS = 4096


def _q(col: str) -> str:
    return '"' + col.replace('"', '""') + '"'


def sql_literal(value) -> str:
    """A Python value as a SQL literal (for the per-partition WHERE clause)."""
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
    """(con, from_sql) for `data`: a FROM fragment (with `con`), or a frame / other input
    resolved on a private spatial connection - the convenience path tests and the guard's
    error path use."""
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
    Validate the partition columns and return the EXISTING (col -> value) combinations,
    sorted - one per partition directory that will be written. Raises ValueError with an
    actionable message on the first violation.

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
    A cheap two-stage scan for good partition columns: a sample screens cardinality, then
    only the promising few columns are measured exactly (distinct count + largest-value
    share). Returns up to `max_suggestions` balanced, low-cardinality, null-free columns,
    best first. `exclude` names the geometry columns (never partition keys).

    `data` is a FROM fragment on `con`, or any add_data input.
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
    # loose screen: the sample can only UNDERcount distinct values, so a column this
    # unique in the sample is certainly too unique overall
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
