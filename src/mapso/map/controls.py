"""Filter bindings: a map filter shown as a synced control widget.

The map's filter holds the state; a control is a view of it. ``refresh()`` re-counts a
control's bins for the viewport and the source's other filters (the crossfilter).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

from mapso.logs import LOGGER
from mapso.map.filters import MultiSelectFilter, RangeFilter
from mapso.map.sources.parquet.stats import HISTOGRAM_BINS
from mapso.widget.controls import CategoryControl, RangeControl, SyncedControl

if TYPE_CHECKING:
    from mapso.map.map import Map

_EPOCH = datetime(1970, 1, 1)


def _q(col: str) -> str:
    return '"' + col.replace('"', '""') + '"'


# ---- wire conversion: Python values <-> what the JS draws ------------------------------

def to_wire(value, is_time: bool) -> float:
    """A column value as the number the control draws: timestamps as epoch ms (naive = UTC)."""
    if not is_time:
        return float(value)
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.timestamp() * 1000.0
        return (value - _EPOCH).total_seconds() * 1000.0
    if isinstance(value, date):
        return (datetime(value.year, value.month, value.day) - _EPOCH).total_seconds() * 1000.0
    raise TypeError(f"can't put a {type(value).__name__} on a time axis: {value!r}")


def from_wire(wire: float, like) -> object:
    """The inverse of to_wire, returning the same type as ``like`` (the column's min)."""
    if isinstance(like, datetime):
        if like.tzinfo is not None:
            return datetime.fromtimestamp(wire / 1000.0, tz=like.tzinfo)
        return _EPOCH + timedelta(milliseconds=wire)
    if isinstance(like, date):
        return (_EPOCH + timedelta(milliseconds=wire)).date()
    return float(wire)


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= 1e-6 * max(1.0, abs(a), abs(b))


def _same_selection(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return _close(a[0], b[0]) and _close(a[1], b[1])


# ---- bindings ------------------------------------------------------------------------------

class FilterBinding:
    """One filter <-> one control: ``apply`` is view -> filter, ``sync`` filter -> view."""

    widget: SyncedControl

    def __init__(self, map: Map, source_name: str, filter_name: str):
        self.map = map
        self.source_name = source_name
        self.filter_name = filter_name
        self.filter = map.filters[source_name][filter_name]
        self.source = map.sources[source_name]
        self.column = self.filter.column
        self.label = self.filter.label or f"{source_name} · {self.column}"

    def sync(self) -> None:
        raise NotImplementedError

    def refresh(self) -> None:
        raise NotImplementedError


class RangeBinding(FilterBinding):
    filter: RangeFilter

    def __init__(self, map: Map, source_name: str, filter_name: str):
        super().__init__(map, source_name, filter_name)
        info = self.source.columns[self.column]
        self.is_time = bool(self.filter.is_timestamp)
        self.lo, self.hi = info.get("min"), info.get("max")
        if self.lo is None or self.hi is None:
            raise ValueError(f"can't build a range control for {self.column!r}: the column has no values")
        self.wire_lo, self.wire_hi = to_wire(self.lo, self.is_time), to_wire(self.hi, self.is_time)
        # one bar per distinct value (a partition column or one with few values)
        self.per_value = (self.column in getattr(self.source, "_partition_columns", ())
                          or bool(info.get("histogram_per_value")))
        self.widget = RangeControl(
            label=self.label,
            kind="time" if self.is_time else "number",
            domain=[self.wire_lo, self.wire_hi],
            bins=self._static_bins(info.get("histogram")),
            selection=self._selection_from_filter(),
        )
        self.widget.on_change(self.apply)

    # ---- bins ----

    def _static_bins(self, histogram) -> dict:
        if histogram is None:
            # a constant column has no histogram: one bar
            xs, counts = [self.wire_lo], [1]
        else:
            xs = [to_wire(x, self.is_time) for x in histogram[self.column].to_list()]
            counts = histogram["count"].to_list()
        if self.is_time and not self.per_value and len(xs) > 1:
            # the column's min/max can be coarser than the scan's bin grid, so refresh()
            # bins raw timestamps on this grid
            self._time_grid = (xs[0] / 1000, xs[-1] / 1000)
        return {"x": xs, "count": counts, "width": self._bin_width(xs), "per_value": self.per_value}

    def _bin_width(self, xs: list[float]) -> float:
        span = self.wire_hi - self.wire_lo
        if self.per_value:
            diffs = [b - a for a, b in zip(xs, xs[1:], strict=False) if b > a]
            return min(diffs) if diffs else (span if span > 0 else 1.0)
        return span / HISTOGRAM_BINS if span > 0 else 1.0

    # ---- view -> filter ----

    def apply(self, selection) -> None:
        if selection is None:
            lo, hi = self.lo, self.hi
        else:
            a, b = float(selection[0]), float(selection[1])
            # snap to the column's exact min/max so a full-width brush is a no-op
            lo = self.lo if a <= self.wire_lo or _close(a, self.wire_lo) else from_wire(a, self.lo)
            hi = self.hi if b >= self.wire_hi or _close(b, self.wire_hi) else from_wire(b, self.hi)
        f = self.filter
        if lo != f.range_lower or hi != f.range_upper:
            self.map._update_filter_property(
                self.source_name, self.filter_name, {"range_lower": lo, "range_upper": hi}
            )

    # ---- filter -> view ----

    def _selection_from_filter(self):
        f = self.filter
        if f.is_noop():
            return None
        try:
            return [to_wire(f.range_lower, self.is_time), to_wire(f.range_upper, self.is_time)]
        except TypeError:
            return None

    def sync(self) -> None:
        wanted = self._selection_from_filter()
        if not _same_selection(wanted, self.widget.selection):
            self.widget.set_value(wanted, notify=False)

    # ---- crossfilter ----

    def refresh(self) -> None:
        parts = self.map._crossfilter_read(self.source_name, self.filter_name)
        if parts is None:
            self.widget.current = None
            return
        read, where, weight, aggregated = parts
        q = _q(self.column)
        count = f"SUM(n_geoms_aggregated * ({weight}))"
        bucket = (self.map.sources[self.source_name].layout.time_bucket.get(self.column)
                  if aggregated and self.is_time and not self.per_value else None)
        try:
            if self.per_value:
                rows = self.map.duckdb_con.sql(
                    f"SELECT {q} AS x, {count} AS c FROM {read} {where} AND {q} IS NOT NULL "
                    f"GROUP BY x ORDER BY x"
                ).fetchall()
                xs = [to_wire(x, self.is_time) for x, _ in rows]
            elif bucket is not None:
                rows = self.map.duckdb_con.sql(self._bucket_spread_sql(read, where, count, bucket)).fetchall()
                span = self.wire_hi - self.wire_lo
                xs = [self.wire_lo + b / HISTOGRAM_BINS * span for b, _ in rows]
            else:
                expr = f"epoch({q})" if self.is_time else q
                grid = getattr(self, "_time_grid", None)
                if self.is_time and grid is not None:  # the scanned histogram's own grid
                    lo, hi = repr(grid[0]), repr(grid[1])
                else:
                    lo = f"epoch(TIMESTAMP '{self.lo}')" if self.is_time else repr(float(self.lo))
                    hi = f"epoch(TIMESTAMP '{self.hi}')" if self.is_time else repr(float(self.hi))
                rows = self.map.duckdb_con.sql(
                    f"SELECT CAST(FLOOR({HISTOGRAM_BINS} * ({expr} - {lo}) / NULLIF({hi} - {lo}, 0)) AS INTEGER) AS b, "
                    f"{count} AS c FROM {read} {where} AND {q} IS NOT NULL GROUP BY b ORDER BY b"
                ).fetchall()
                span = self.wire_hi - self.wire_lo
                xs = [self.wire_lo + (b or 0) / HISTOGRAM_BINS * span for b, _ in rows]
        except Exception as exc:  # a crossfilter is a nicety: never break the render for it
            LOGGER.debug("control refresh for %s.%s failed: %s", self.source_name, self.column, exc)
            return
        self.widget.current = {"x": xs, "count": [float(c or 0) for _, c in rows]}


    def _bucket_spread_sql(self, read: str, where: str, count: str, bucket: str) -> str:
        """Bin counts for a time dimension read from a tile, whose rows hold bucket starts.

        Each bucket's count is spread over the bins it overlaps, in proportion to the overlap.
        """
        q = _q(self.column)
        n = HISTOGRAM_BINS
        lo, hi = f"epoch(TIMESTAMP '{self.lo}')", f"epoch(TIMESTAMP '{self.hi}')"
        return f"""
            WITH buckets AS (
                SELECT greatest(epoch({q}), {lo}) AS t0,
                       least(epoch({q} + INTERVAL '1 {bucket}'), {hi}) AS t1,
                       {count} AS c
                FROM {read} {where} AND {q} IS NOT NULL
                GROUP BY {q}
            ),
            spread AS (
                SELECT t0, t1, c, unnest(range(
                    CAST(FLOOR({n} * (t0 - {lo}) / ({hi} - {lo})) AS BIGINT),
                    CAST(FLOOR({n} * (t1 - {lo}) / ({hi} - {lo})) AS BIGINT) + 1)) AS b
                FROM buckets WHERE t1 >= t0 AND {hi} > {lo}
            )
            SELECT b, SUM(CASE WHEN t1 = t0 THEN c ELSE c * greatest(0.0,
                       least(t1, {lo} + (b + 1) * ({hi} - {lo}) / {n})
                       - greatest(t0, {lo} + b * ({hi} - {lo}) / {n})) / (t1 - t0) END) AS c
            FROM spread
            GROUP BY b HAVING SUM(c) > 0
            ORDER BY b
        """


class CategoryBinding(FilterBinding):
    filter: MultiSelectFilter

    def __init__(self, map: Map, source_name: str, filter_name: str):
        super().__init__(map, source_name, filter_name)
        counts = self._counts(static=True) or {}
        self.widget = CategoryControl(
            label=self.label,
            options=[{"value": v, "count": counts.get(str(v))} for v in self.filter.options],
            selected=list(self.filter.selected),
        )
        self.widget.on_change(self.apply)

    def apply(self, selected) -> None:
        if set(selected) != set(self.filter.selected):
            self.map._update_filter_property(self.source_name, self.filter_name, {"selected": list(selected)})

    def sync(self) -> None:
        if set(self.widget.selected) != set(self.filter.selected):
            self.widget.set_value(list(self.filter.selected), notify=False)

    def _counts(self, static: bool = False) -> dict[str, float] | None:
        parts = self.map._crossfilter_read(self.source_name, self.filter_name, static=static)
        if parts is None:
            return None
        read, where, weight, _ = parts
        q = _q(self.column)
        try:
            rows = self.map.duckdb_con.sql(
                f"SELECT {q} AS v, SUM(n_geoms_aggregated * ({weight})) AS c FROM {read} {where} "
                f"AND {q} IS NOT NULL GROUP BY v"
            ).fetchall()
        except Exception as exc:
            LOGGER.debug("control counts for %s.%s failed: %s", self.source_name, self.column, exc)
            return None
        return {str(v): float(c or 0) for v, c in rows}

    def refresh(self) -> None:
        counts = self._counts()
        if counts is not None:
            self.widget.current = counts


def make_binding(map: Map, source_name: str, filter_name: str) -> FilterBinding | None:
    """The binding for a filter, or None for a filter type with no control."""
    f = map.filters[source_name][filter_name]
    if isinstance(f, RangeFilter):
        return RangeBinding(map, source_name, filter_name)
    if isinstance(f, MultiSelectFilter):
        return CategoryBinding(map, source_name, filter_name)
    LOGGER.info("no control for filter %r of type %s", filter_name, type(f).__name__)
    return None
