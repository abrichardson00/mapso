"""Column classification into dimensions (group keys), measures and passthrough columns.

Roles are probed from the base table, or declared up front (``roles=``, an Overture spec).
"""

from __future__ import annotations

from mapso.config import DUCKDB_NUMERIC_TYPES, DUCKDB_TIMESTAMP_TYPES, RESERVED_COLUMNS
from mapso.logs import LOGGER

# finest -> coarsest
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
            # pin partition columns' types for the hive read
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

            # timestamps become bucketed dimensions so time filtering stays exact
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
        # partition columns must be dimensions, so tile groups never span partitions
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
