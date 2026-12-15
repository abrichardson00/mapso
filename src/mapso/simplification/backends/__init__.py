"""
Compute backends: the engine-specific stats scan, densest-bin probe and zoom cascade.

`table` is whatever handle the engine queries with (a named DuckDB table today).
"""

from abc import ABC, abstractmethod

from mapso.simplification.base import DatasetStats, ZoomPlan

__all__ = ["SimplificationBackend"]


class SimplificationBackend(ABC):
    """Engine-specific execution of the simplification pipeline."""

    @abstractmethod
    def scan_stats(self, table) -> DatasetStats:
        """One-time scan of the base table feeding a SimplificationPolicy its stats."""
        ...

    @abstractmethod
    def densest_bin(self, table, bin_lengths: dict[str, float]) -> int:
        """Max features in any grid cell; `bin_lengths` is degrees per geometry family."""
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
