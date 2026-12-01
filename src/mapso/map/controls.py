"""
Filter bindings: a map filter shown as a synced control widget.

The MAP is the single state store. A control is a VIEW of one of its filters
(``map.filters[source][name]``), never the owner of a value: a brush or click in any
view becomes ``map._update_filter_property(...)``, and the control's trait is then pushed
back out to every view (see ``mapso.widget.controls``). A control therefore starts from
the filter's current state - re-creating it, or mounting a new view, shows the brush
that is already applied - and a freshly added filter keeps every row, so its control
starts with no brush / everything selected, which ``Filter.is_noop()`` leaves out of the
render SQL (merely displaying a control must not trigger the raw full-res fallback).

Crossfilter: ``refresh()`` re-counts a control's bins for the current map state - the
viewport plus every OTHER filter on the source - through the ordinary parquet read path
(the zoom-matched tile, bbox-pruned, with the time-bucket widening/weighting the render
uses), and sends them as the control's ``current`` trait. Exact for dimensions and at
full resolution; on an aggregated tile a measure column is binned by its per-bin mean,
an estimate (the same one the render makes).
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
    """A column value as the number the control draws: numbers as-is, timestamps as epoch
    milliseconds (a naive timestamp is taken as UTC, matching DuckDB's epoch())."""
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
    """The inverse of to_wire, producing the same Python type as ``like`` (the column's
    min) so the filter's bounds stay comparable with the column's values: a DATE column
    gets dates (whole days), a timestamp column datetimes, a number a float."""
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
    """One filter <-> one control. ``widget`` is the synced control; ``apply`` is the
    view -> filter direction, ``sync`` the filter -> view one, ``refresh`` the crossfilter."""

    widget: SyncedControl

    def __init__(self, map: Map, source_name: str, filter_name: str):
        self.map = map
        self.source_name = source_name
        self.filter_name = filter_name
        self.filter = map.filters[source_name][filter_name]
        self.source = map.sources[source_name]
        self.column = self.filter.column
        self.label = f"{source_name} · {self.column}"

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
        # a hive partition column's histogram is one bar per distinct value (its stats
        # come from the partition values), so the crossfilter groups by value too
        self.per_value = self.column in getattr(self.source, "_partition_columns", ())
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
            # a constant column (scan_columns scans no histogram when min == max): one bar
            xs, counts = [self.wire_lo], [1]
        else:
            xs = [to_wire(x, self.is_time) for x in histogram[self.column].to_list()]
            counts = histogram["count"].to_list()
        return {"x": xs, "count": counts, "width": self._bin_width(xs)}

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
            # snap to the column's exact min/max objects: a brush reaching the edge is
            # then provably a no-op (is_noop compares against those same values)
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
        read, where, weight = parts
        q = _q(self.column)
        count = f"SUM(n_geoms_aggregated * ({weight}))"
        try:
            if self.per_value:
                rows = self.map.duckdb_con.sql(
                    f"SELECT {q} AS x, {count} AS c FROM {read} {where} AND {q} IS NOT NULL "
                    f"GROUP BY x ORDER BY x"
                ).fetchall()
                xs = [to_wire(x, self.is_time) for x, _ in rows]
            else:
                expr = f"epoch({q})" if self.is_time else q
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
        read, where, weight = parts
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
