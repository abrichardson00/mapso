"""
Compute backends: the engine-specific execution of a simplification plan against a
dataset - the one-time stats scan, the densest-bin probe, and the per-zoom
simplification cascade.

Backends speak the same spatial SQL dialect (DuckDB spatial and Spark SQL + Sedona
expose essentially the same ST_* functions), so the interface is engine-agnostic:
`table` is whatever handle the engine queries with (a named DuckDB table today, a
Spark DataFrame / Arrow batch later). Materialisation is backend-specific: the DuckDB
backend fills the shared `zooms` schema on its connection, and the source spills those
tables to parquet afterwards.
"""

from abc import ABC, abstractmethod

from mapso.simplification.base import DatasetStats, ZoomPlan

__all__ = ["SimplificationBackend"]


class SimplificationBackend(ABC):
    """Engine-specific execution of the simplification pipeline (see module docstring)."""

    @abstractmethod
    def scan_stats(self, table) -> DatasetStats:
        """One-time scan of the base table feeding a SimplificationPolicy its stats."""
        ...

    @abstractmethod
    def densest_bin(self, table, bin_lengths: dict[str, float]) -> int:
        """Max features in any lon/lat grid cell (clustering probe). `bin_lengths` maps
        each geometry family (POINT/LINE/POLYGON/OTHER) to its bin length in degrees, so
        the probe measures the same per-family placement grid the tiles are built on."""
        ...

    @abstractmethod
    def build_zoom_tables(
        self,
        table,
        plan: ZoomPlan,
        dimensions: list[str],
        measures: list[str],
        passthrough: list[str],
        time_buckets: dict,
    ) -> None:
        """Materialise the per-zoom simplified tables for `plan` (backend-specific storage)."""
        ...
