"""
Column statistics: per-column min/max, histograms, quantiles, distinct values and a
default filter type - what layers use for data-driven colour/size and what add_filter
uses to pick a filter type. Plus the geometry-type census.

``scan_column_stats`` is a plain function over any pair of FROM fragments (the
full-resolution data and, optionally, the most-aggregated tile), so a source reads it off
its parquet, its in-memory tables or a registered frame alike.
"""

from __future__ import annotations

import polars as pl
from duckdb import DuckDBPyConnection

from mapso.config import DUCKDB_NUMERIC_TYPES, DUCKDB_TIMESTAMP_TYPES, STORAGE_COLUMNS
from mapso.logs import LOGGER

HISTOGRAM_BINS = 100
MULTISELECT_MAX_DISTINCT = 500
_QUANTILE_PS = [i / 20 for i in range(21)]


def _q(col: str) -> str:
    return '"' + col.replace('"', '""') + '"'


def scan_column_stats(
    con: DuckDBPyConnection,
    base_src: str,
    tile_src: str | None,
    describe_sql: str,
    skip_columns: set[str],
    partition_values: dict[str, list] | None = None,
) -> tuple[dict, dict]:
    """(columns, geometry_types) for the relation `base_src`.

    :param base_src: FROM fragment of the full-resolution data.
    :param tile_src: FROM fragment of the most-aggregated tile (for the
        ``n_geoms_aggregated`` spread, which is 1 on every base row), or None.
    :param describe_sql: the DESCRIBE statement yielding the column list.
    :param skip_columns: storage-internal columns never surfaced.
    :param partition_values: hive partition column -> its distinct values; their min/max
        and histogram come from here (DuckDB 1.5.5 has an internal error on MIN/MAX over a
        hive-restored timestamp column).
    """
    partition_values = partition_values or {}
    columns: dict = {}
    table_columns = (
        con.sql(describe_sql).pl()[["column_name", "column_type"]]
        .rename({"column_type": "data_type"})
    )
    for row in table_columns.iter_rows(named=True):
        col, dtype = row["column_name"], row["data_type"]
        if col in skip_columns:
            continue
        # every column carries its type, even one no branch below scans (BOOLEAN, ...):
        # layer styling reads it for any color_by column
        columns[col] = {"data_type": dtype}
        if dtype == "VARCHAR":
            _scan_varchar(con, base_src, col, columns[col])
        if dtype in DUCKDB_NUMERIC_TYPES or dtype in DUCKDB_TIMESTAMP_TYPES:
            if col in partition_values:
                _scan_partition_column(con, base_src, col, dtype, partition_values[col], columns[col])
            else:
                _scan_numeric(con, base_src, tile_src, col, dtype, columns[col])

    census = con.execute(
        f"SELECT geom_type, COUNT(*) AS cnt FROM {base_src} GROUP BY geom_type"
    ).pl()
    census = (census.with_columns(pl.col("geom_type").str.strip_prefix("MULTI").alias("geom_type"))
              .group_by("geom_type").agg(pl.col("cnt").sum()).sort("cnt", descending=True))
    geometry_types = dict(zip(census["geom_type"].to_list(), census["cnt"].to_list(),
                             strict=True))
    LOGGER.debug("scanned columns: %s", columns)
    return columns, geometry_types


def _scan_varchar(con, base_src, col, info):
    info["data_type"] = "VARCHAR"
    distinct_vals = con.sql(
        f"SELECT DISTINCT {_q(col)} FROM {base_src} WHERE {_q(col)} IS NOT NULL ORDER BY {_q(col)}"
    ).pl()[col]
    if len(distinct_vals) <= MULTISELECT_MAX_DISTINCT:
        info["distinct_values"] = distinct_vals
        info["colormap"] = {distinct_vals[i]: i / len(distinct_vals) for i in range(len(distinct_vals))}
        info["default_filter_type"] = "multiselect"
    else:
        info["default_filter_type"] = "equals"


def _not_null(col: str, is_timestamp: bool) -> str:
    # isnan is only defined for floats, so only apply it to numeric columns
    q = _q(col)
    return f"{q} IS NOT NULL" if is_timestamp else f"(NOT isnan({q})) AND ({q} IS NOT NULL)"


def _scan_partition_column(con, base_src, col, dtype, values, info):
    """A partition column's min/max is exactly the min/max of its partition values, which
    we already hold; the histogram is the per-partition count (GROUP BY works)."""
    is_timestamp = dtype in DUCKDB_TIMESTAMP_TYPES
    info["data_type"] = dtype
    min_value, max_value = min(values), max(values)
    info["min"], info["max"] = min_value, max_value
    info["histogram"] = con.sql(
        f"SELECT {_q(col)} AS {_q(col)}, COUNT(*) AS count FROM {base_src} GROUP BY {_q(col)} ORDER BY {_q(col)}"
    ).pl()
    info["default_filter_type"] = "range"
    if not is_timestamp and max_value != min_value:
        lo, hi = min_value, max_value
        info["normalize_mapping"] = lambda x, lo=lo, hi=hi: (x - lo) / (hi - lo) if hi != lo else 0.0
        info["quantiles"] = con.sql(
            f"SELECT quantile_cont({_q(col)}, {_QUANTILE_PS}) FROM {base_src} WHERE {_not_null(col, False)}"
        ).fetchone()[0]


def _few_values(con, base_src, q, not_null, limit) -> bool:
    """At most `limit` distinct non-null values. approx_count_distinct (HyperLogLog) rules
    out a high-cardinality column cheaply; only a near-limit one pays for the exact count."""
    approx = con.sql(f"SELECT approx_count_distinct({q}) FROM {base_src} WHERE {not_null}").fetchone()[0]
    if approx is None or approx > 2 * limit:
        return False
    return con.sql(f"SELECT COUNT(DISTINCT {q}) FROM {base_src} WHERE {not_null}").fetchone()[0] <= limit


def _scan_numeric(con, base_src, tile_src, col, dtype, info):
    is_timestamp = dtype in DUCKDB_TIMESTAMP_TYPES
    info["data_type"] = dtype
    q, not_null = _q(col), _not_null(col, is_timestamp)

    mins = [con.sql(f"SELECT MIN({q}) FROM {base_src} WHERE {not_null}").fetchone()[0]]
    maxs = [con.sql(f"SELECT MAX({q}) FROM {base_src} WHERE {not_null}").fetchone()[0]]
    if tile_src is not None:
        mins.append(con.sql(f"SELECT MIN({q}) FROM {tile_src} WHERE {not_null}").fetchone()[0])
        maxs.append(con.sql(f"SELECT MAX({q}) FROM {tile_src} WHERE {not_null}").fetchone()[0])
    min_value = min([v for v in mins if v is not None], default=None)
    max_value = max([v for v in maxs if v is not None], default=None)
    info["min"], info["max"] = min_value, max_value

    if max_value is None or min_value is None or max_value == min_value:
        return
    bins = HISTOGRAM_BINS
    if col != "n_geoms_aggregated" and _few_values(con, base_src, q, not_null, bins):
        # one bar per value: binned into HISTOGRAM_BINS even steps, a column holding a
        # few values (hours, years, a 1-4 score) drew a comb of bars with gaps between
        info["histogram"] = con.sql(
            f"SELECT {q}, COUNT(*) AS count FROM {base_src} WHERE {not_null} GROUP BY {q} ORDER BY {q}"
        ).pl()
        info["histogram_per_value"] = True
        if is_timestamp:
            info["default_filter_type"] = "range"
            return
    elif is_timestamp:
        info["histogram"] = con.sql(f"""--sql
            WITH bounds AS (
                SELECT epoch(MIN({q})) AS mn, epoch(MAX({q})) AS mx
                FROM {base_src} WHERE {q} IS NOT NULL
            ),
            with_bins AS (
                SELECT
                    FLOOR({bins} * (epoch({q}) - mn) / (mx - mn)) AS bin,
                    -- make_timestamp(microseconds) is a naive timestamp, like epoch()'s
                    -- input: to_timestamp() is a TIMESTAMPTZ, which a cast to TIMESTAMP
                    -- moved into the SESSION's time zone (bins two hours past the data
                    -- on a CEST machine)
                    make_timestamp(CAST((((FLOOR({bins} * (epoch({q}) - mn) / (mx - mn)) / {bins}) * (mx - mn)) + mn) * 1e6 AS BIGINT)) AS {q}
                FROM {base_src}, bounds WHERE {q} IS NOT NULL
            )
            SELECT FIRST({q}) AS {q}, COUNT(*) AS count FROM with_bins GROUP BY bin ORDER BY {q}
        """).pl()
        info["default_filter_type"] = "range"
        return

    dist = max_value - min_value
    if dist <= 0.00000001:
        return
    if info.get("histogram_per_value"):
        pass
    elif col == "n_geoms_aggregated":
        info["histogram"] = pl.from_dict(
            {col: [i + min_value for i in range(dist)], "count": [1 for _ in range(dist)]}
        )
    else:
        info["histogram"] = con.sql(f"""--sql
            WITH with_bins AS (
                SELECT
                    FLOOR({bins} * ({q} - {min_value}) / ({dist})) AS bin,
                    ((FLOOR({bins} * ({q} - {min_value}) / ({dist})) / {bins}) * {dist}) + {min_value} AS {q}
                -- a NULL would make a NULL bin, which a range control can't place
                FROM {base_src} WHERE {not_null}
            )
            SELECT FIRST({q}) AS {q}, COUNT(*) AS count FROM with_bins GROUP BY bin ORDER BY {q}
        """).pl()
    info["normalize_mapping"] = (
        lambda x, lo=min_value, hi=max_value: (x - lo) / (hi - lo) if hi != lo else 0.0
    )
    info["default_filter_type"] = "range"
    # Quantiles for non-linear ("quantile classification") colour stops - so a skewed
    # column (e.g. population) spreads colour across the data instead of collapsing to one
    # hue. Measure n_geoms_aggregated on the most-aggregated tile (it is 1 for every base
    # row, so its spread only exists in the tiles).
    qsrc = tile_src if col == "n_geoms_aggregated" and tile_src is not None else base_src
    info["quantiles"] = con.sql(
        f"SELECT quantile_cont({q}, {_QUANTILE_PS}) FROM {qsrc} WHERE {not_null}"
    ).fetchone()[0]


class StatsMixin:
    """Expects on ``self``: ``name``, ``con``, ``layout``, ``_partition_columns``,
    ``_partition_specs``, ``_parquet_url``, ``_from_cache``, ``columns``, ``geometry_types``."""

    #: storage-internal columns of the exported parquet, never surfaced as data columns
    _SCAN_SKIP_COLUMNS = set(STORAGE_COLUMNS)

    def _scan_sources(self) -> tuple[str, str | None, str, set]:
        """(base_src, tile_src, describe_sql, skip_columns) for scan_columns.

        Split out so a source whose full-resolution data is too big to scan can point the
        stats elsewhere - OvertureSource reads them off its aggregated tiles, which are a
        complete (if binned) census of the same data.
        """
        layout = self.layout
        if self._partition_columns or self._parquet_url is not None or self._from_cache:
            base_src = self._read_sql(layout.parquet_files["full"])
            tile_src = (self._read_sql(layout.parquet_files[layout.min_zoom_simplified])
                        if layout.max_zoom_simplified > 0 else None)
            return base_src, tile_src, f"DESCRIBE SELECT * FROM {base_src}", self._SCAN_SKIP_COLUMNS
        tile_src = (f"zooms.{self.name}_{layout.min_zoom_simplified}"
                    if layout.max_zoom_simplified > 0 else None)
        # the in-memory base table still carries the real geometry columns; skip them so
        # this path surfaces the same data columns as the parquet paths (which never see
        # them, the export having encoded geometry). They only ever produced empty entries.
        return self.name, tile_src, f"DESCRIBE {self.name}", {"geom", "centroid"}

    def scan_columns(self):
        """Populate self.columns / self.geometry_types (see scan_column_stats). For
        partitioned and remote-attach sources the in-memory tables are gone by this point,
        so the stats come from the (exported or remote) parquet - exactly what the read
        path sees."""
        base_src, tile_src, describe_sql, skip_columns = self._scan_sources()
        partition_values = {c: [spec[c] for spec in self._partition_specs]
                            for c in self._partition_columns} if self._partition_specs else {}
        self.columns, self.geometry_types = scan_column_stats(
            self.con, base_src, tile_src, describe_sql, skip_columns, partition_values,
        )
