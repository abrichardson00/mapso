"""
Column classification: which input columns are cube DIMENSIONS (GROUP BY keys - filtering
them on an aggregated view is exact), which are MEASURES (numeric, aggregated as mean +
sum) and which are PASSTHROUGH (a representative value per bin).

Two ways in: probe the base table (``COUNT(DISTINCT)`` per column, a timestamp becomes a
dimension bucketed to the finest granularity that fits the cardinality budget), or take
roles DECLARED up front (``roles=`` on add_data, or an Overture theme spec) - the only
option when the data is too big to probe.
"""

from __future__ import annotations

from mapso.config import DUCKDB_NUMERIC_TYPES, DUCKDB_TIMESTAMP_TYPES, RESERVED_COLUMNS
from mapso.logs import LOGGER

# finest -> coarsest; a timestamp dimension is truncated to the finest granularity that
# keeps the bucket count within the cardinality budget, so time filtering an aggregated
# view is exact to that granularity.
TIME_GRANULARITIES = ("second", "minute", "hour", "day", "month", "year")


class ClassifyMixin:
    """Expects on ``self``: ``name``, ``con``, ``layout``, ``_dimensions_override``,
    ``_dimension_max_cardinality``, ``_partition_columns``."""

    def _choose_time_granularity(self, col: str) -> str:
        """Finest truncation whose distinct bucket count fits the cardinality budget."""
        for gran in TIME_GRANULARITIES:
            n = self.con.sql(
                f"SELECT COUNT(DISTINCT date_trunc('{gran}', {col})) FROM {self.name}"
            ).fetchone()[0]
            if n <= self._dimension_max_cardinality:
                return gran
        return "year"

    def _classify_columns(self):
        """Probe the base table to sort its columns into roles (see module docstring)."""
        described = self.con.sql(f"DESCRIBE {self.name}").pl()
        if self._partition_columns:
            # the hive read restores partition columns from the directory names; pin them
            # to their real (post date-normalisation) types so the read schema matches the
            # unpartitioned build
            self.layout.partition_types = {row["column_name"]: row["column_type"]
                                           for row in described.iter_rows(named=True)
                                           if row["column_name"] in self._partition_columns}
        dims, measures, passthrough, time_bucket = [], [], [], {}
        for row in described.iter_rows(named=True):
            col, dtype = row["column_name"], row["column_type"]
            if col in RESERVED_COLUMNS:
                continue
            is_time = dtype in DUCKDB_TIMESTAMP_TYPES

            if self._dimensions_override is not None:
                if col in self._dimensions_override:
                    dims.append(col)
                    if is_time:
                        time_bucket[col] = self._choose_time_granularity(col)
                elif dtype in DUCKDB_NUMERIC_TYPES:
                    measures.append(col)
                else:
                    passthrough.append(col)
                continue

            # auto: timestamps become bucketed dimensions so time filtering stays exact
            if is_time:
                dims.append(col)
                time_bucket[col] = self._choose_time_granularity(col)
                continue

            n_distinct = self.con.sql(f"SELECT COUNT(DISTINCT {col}) FROM {self.name}").fetchone()[0]
            if n_distinct <= self._dimension_max_cardinality:
                dims.append(col)
            elif dtype in DUCKDB_NUMERIC_TYPES:
                measures.append(col)
            else:
                passthrough.append(col)

        self._set_roles(dims, measures, passthrough, time_bucket)

    def _classify_declared(self, dimensions, measures, passthrough, time_bucket=None):
        """Roles stated outright (a theme spec, a ``roles=`` argument): no probing."""
        self._set_roles(list(dimensions), list(measures), list(passthrough),
                        dict(time_bucket or {}))

    def _set_roles(self, dims, measures, passthrough, time_bucket):
        # partition columns are FORCED to be dimensions: with the partition value in the
        # tile group key, groups can never collide across partitions, so a plain union of
        # the partition files equals the unpartitioned build, and filtering on a partition
        # column stays exact on aggregated views (and prunes to that partition's files)
        for c in self._partition_columns:
            if c in measures:
                measures.remove(c)
            if c in passthrough:
                passthrough.remove(c)
            if c not in dims:
                dims.append(c)
        layout = self.layout
        layout.dimensions, layout.measures, layout.passthrough = dims, measures, passthrough
        layout.time_bucket = time_bucket
        LOGGER.debug("%s: dims=%s measures=%s passthrough=%s time_bucket=%s",
                     self.name, dims, measures, passthrough, time_bucket)
