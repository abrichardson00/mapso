import altair as alt
import marimo as mo
import polars as pl

from mapso.config import DUCKDB_NUMERIC_TYPES, DUCKDB_TIMESTAMP_TYPES
from mapso.map import Map
from mapso.map.filters import RangeFilter
from mapso.map.sources import Source

alt.renderers.set_embed_options(actions=False)


def _apply_range_change(map: Map, source_name: str, filter_name: str, value):
    """on_change handler for one range chart - push the brushed range into the filter."""
    source = map.sources[source_name]
    filter = map.filters[source_name][filter_name]

    # no brush (or a cleared one) -> fall back to the column's full range
    if value is None or len(value) == 0:
        range_lower = source.columns[filter.column]["min"]
        range_upper = source.columns[filter.column]["max"]
    else:
        range_lower = value[filter.column].min()
        range_upper = value[filter.column].max()

    if (range_lower != filter.range_lower) or (range_upper != filter.range_upper):
        map._update_filter_property(
            source_name, filter_name, {"range_lower": range_lower, "range_upper": range_upper}
        )


def filter_controls(map: Map):
    """
    Build one brushable range chart per range filter on a map, without any layout around
    them. Returns ``(charts, filters_changed)``:

    - ``charts`` maps ``(source_name, column)`` to an ``mo.ui.altair_chart``. Display one
      directly (its own cell, a layout, or a Studio view) - brushing it filters the map.
    - ``filters_changed`` is a marimo state getter. Call it (a bare reference) in any cell
      whose output should refresh when a filter changes, so that cell re-runs on every brush:

          charts, filters_changed = filter_controls(m)
          time_filter = charts[("events", "timestamp")]
          ...
          filters_changed()                 # <- re-run this cell on any filter change
          m.get_data_in_polygons("events")  # ...so the selection tracks the filters

    The controls are CACHED on the map and built only once. This matters because ``m`` is
    itself reactive: a cell that calls ``filter_controls(m)`` references ``m`` and so re-runs
    when the map moves - without caching that would rebuild fresh (unbrushed) charts, which
    fire an empty on_change and reset the filter. Returning the cached charts keeps the
    brush (and applied range) intact across map interactions.

    (An ``mo.ui.array``/``dictionary`` of charts would be a single reactive element but does
    not render the live charts - hence separate elements for display + a state signal for
    the reactivity, which is marimo's way to re-run cells from a backend on_change.)
    """
    cached = getattr(map, "_filter_controls", None)
    if cached is not None:
        return cached

    get_changed, set_changed = mo.state(0)

    def make_handler(source_name: str, filter_name: str):
        def handler(value):
            _apply_range_change(map, source_name, filter_name, value)
            set_changed(lambda v: v + 1)  # signal a filter change so dependent cells re-run
        return handler

    charts = {}
    for source_name, source in map.sources.items():
        if source_name not in map.filters:
            continue
        for filter_name, filter in map.filters[source_name].items():
            if isinstance(filter, RangeFilter):
                charts[(source_name, filter.column)] = mo.ui.altair_chart(
                    _range_chart(source, filter),
                    on_change=make_handler(source_name, filter_name),
                )

    controls = (charts, get_changed)
    try:
        map._filter_controls = controls  # cache so a re-run returns the same charts
    except Exception:
        pass
    return controls


def filter_options(map: Map):
    """
    Build the filter controls for a map as one panel. Returns ``(panel, filters_changed)``:

    - ``panel`` is an ``mo.accordion`` of the range charts from :func:`filter_controls` -
      display it directly (e.g. ``mo.hstack([panel, m])``). Each chart brushes to filter
      the map.
    - ``filters_changed`` is the same state getter :func:`filter_controls` returns.

    The charts are cached on the map (see filter_controls), so re-running the calling cell
    keeps the brush and the applied range intact.
    """
    charts, get_changed = filter_controls(map)
    panels = {f"{source_name} · {column}": chart for (source_name, column), chart in charts.items()}
    return mo.accordion(panels), get_changed


def _range_chart(source: Source, filter: RangeFilter):
    col = filter.column
    if source.columns[col]["data_type"] in DUCKDB_TIMESTAMP_TYPES:
        is_timestamp = True
    elif source.columns[col]["data_type"] in DUCKDB_NUMERIC_TYPES:
        is_timestamp = False
    else:
        raise ValueError("Trying to add a range filter on a non numeric / timestamp value...")

    histogram = source.columns[col].get("histogram")
    if histogram is None:
        # degenerate column: scan_columns scans no histogram when min == max (a constant
        # column, e.g. a date column with one distinct date in the data). Fall back to a
        # minimal bar so the chart (and its x-domain) still renders; brushing such a
        # column is a no-op, which is the correct behaviour for a constant range.
        lo, hi = source.columns[col].get("min"), source.columns[col].get("max")
        if lo is None or hi is None:
            raise ValueError(f"can't chart a range filter for {col!r}: the column has no values")
        values = [lo] if lo == hi else [lo, hi]
        histogram = pl.DataFrame({col: values, "count": [1] * len(values)})

    # An explicit x-ONLY interval brush. Without this, marimo auto-detects the selection
    # type for a bar chart and can add a 2-D (x+y) brush, so the returned rows depend on
    # where you drag *vertically* over the bars (the classic "only a selection over the
    # middle shows data" bug). Constraining to the x/time axis makes brushing return exactly
    # the rows in the time range. Defining our own param also makes marimo use it verbatim.
    brush = alt.selection_interval(encodings=["x"], name="range")

    chart = (
        alt.Chart(histogram)
        .mark_bar()
        .encode(
            x=alt.X(
                field=col,
                type="temporal" if is_timestamp else "quantitative",
                title=None,
                # only the two edge values are labelled; flush-align them so the first
                # and last labels stay inside the chart, and show timestamps as years
                # (the full ISO timestamp is clipped at the container edge)
                axis=alt.Axis(
                    values=[histogram[col].min(), histogram[col].max()],
                    labelFlush=True,
                    **({"format": "%Y"} if is_timestamp else {}),
                ),
            ),
            y=alt.Y(
                field="count",
                stack=False,
                aggregate="sum",
                title=None,
                axis=None,
            ),
            tooltip=[alt.Tooltip(field=col), alt.Tooltip(field="count")],
        )
        .add_params(brush)
    )

    return chart.properties(height=50, width="container", config={"axis": {"grid": False}})
