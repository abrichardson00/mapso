"""
Partitioning support for add_data: validation of user-provided partition columns, plus a
lightweight scan that SUGGESTS good partition columns when the input is too big to build
in one go.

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

import polars as pl

from mapso.map.preprocess import _GEOM_COL_ALIASES, _LATLON_ALIASES

# characters that would break the {col}={value} directory layout or the glob reads of it:
# path separators, glob metacharacters, quote/SQL breakage, and '=' (hive splits key=value
# on it, so a value containing '=' makes the column silently disappear)
UNSAFE_VALUE_CHARS = set('/\\*?"<>|=\'[]')

# cap on the total number of partition directories (product of distinct values)
DEFAULT_MAX_PARTITIONS = 4096


def validate_partitions(
    df: pl.DataFrame,
    partitions: list[str],
    max_cardinality: int,
    reserved: set[str],
    max_partitions: int = DEFAULT_MAX_PARTITIONS,
) -> list[dict]:
    """
    Validate the partition columns and return the EXISTING (col -> value) combinations,
    sorted - one per partition directory that will be written. Raises ValueError with an
    actionable message on the first violation.
    """
    if len(set(partitions)) != len(partitions):
        raise ValueError(f"duplicate partition columns: {partitions}")
    for c in partitions:
        if c not in df.columns:
            raise ValueError(f"partition column {c!r} is not a column of the input dataframe")
        if c in reserved:
            raise ValueError(
                f"partition column {c!r} is a reserved/derived column and can't be partitioned on"
            )
        n_null = df[c].null_count()
        if n_null:
            raise ValueError(
                f"partition column {c!r} contains {n_null:,} null value(s); partition columns "
                f"must be non-null - null-fill the column before partitioning on it"
            )
        n = df[c].n_unique()
        if n > max_cardinality:
            raise ValueError(
                f"partition column {c!r} has {n:,} distinct values; at most {max_cardinality} "
                f"are allowed (partition columns become filter dimensions, so they must be "
                f"low-cardinality)"
            )
        for v in df[c].unique().to_list():
            s = str(v)
            bad = sorted({ch for ch in s if ch in UNSAFE_VALUE_CHARS})
            if not s or bad:
                raise ValueError(
                    f"partition value {v!r} in column {c!r} is not safe for the "
                    f"{{col}}={{value}} partition directories"
                    + (f" (offending characters: {''.join(bad)})" if bad else " (empty value)")
                )

    rows = df.select(partitions).unique().sort(partitions).iter_rows(named=True)
    specs = [dict(row) for row in rows]
    if not specs:
        raise ValueError("the input dataframe is empty - nothing to partition")
    if len(specs) > max_partitions:
        raise ValueError(
            f"partitioning on {partitions} yields {len(specs):,} partitions; at most "
            f"{max_partitions:,} are allowed (use fewer or lower-cardinality columns)"
        )
    return specs


def _geometry_columns(df: pl.DataFrame) -> set[str]:
    """The columns preprocess_df would consume as the geometry (geom aliases, lat/lon pairs)."""
    lower_to_actual = {c.lower(): c for c in df.columns}
    excluded = {lower_to_actual[a] for a in _GEOM_COL_ALIASES if a in lower_to_actual}
    for pair in _LATLON_ALIASES:
        excluded.update(lower_to_actual[a] for a in pair if a in lower_to_actual)
    return excluded


def suggest_partition_columns(
    df: pl.DataFrame,
    max_cardinality: int = 50,
    sample_size: int = 250_000,
    max_suggestions: int = 3,
) -> list[str]:
    """
    A cheap two-stage scan for good partition columns: a seeded sample screens
    cardinality, then only the promising few columns are measured exactly (distinct
    count + largest-value share). Returns up to `max_suggestions` balanced,
    low-cardinality, null-free columns, best first. Geometry-ish columns are skipped.
    """
    if df.height == 0:
        return []
    candidates = [c for c in df.columns if c not in _geometry_columns(df)]

    sample = df.sample(min(sample_size, df.height), seed=42) if df.height > sample_size else df
    prelim = []
    for c in candidates:
        try:
            n_sample = sample[c].n_unique()
        except Exception:
            continue
        # loose screen: the sample can only UNDERcount distinct values, so a column this
        # unique in the sample is certainly too unique overall
        if 2 <= n_sample <= 3 * max_cardinality:
            prelim.append(c)

    scored = []
    for c in prelim:
        if df[c].null_count():
            continue
        n = df[c].n_unique()
        if not (2 <= n <= max_cardinality):
            continue
        max_share = df[c].value_counts(sort=True)["count"][0] / df.height
        if max_share > 0.8:
            continue  # one value dominates: partitioning barely splits the work
        scored.append((1.0 - max_share, -n, c))
    scored.sort(reverse=True)
    return [c for _, _, c in scored[:max_suggestions]]
