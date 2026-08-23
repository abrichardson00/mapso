import marimo as mo
import altair as alt
from map_package.config import DUCKDB_NUMERIC_TYPES, DUCKDB_TIMESTAMP_TYPES
from map_package.map.sources import Source
from map_package.map.filters import RangeFilter
from map_package.map import Map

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


def filter_options(map: Map):
    """
    Build a renderable panel of filter controls for a map. Returns an ``mo.accordion``
    that can be displayed directly (e.g. ``mo.hstack([filter_options(m), m.show()])``);
    each control carries its own ``on_change`` so brushing a range updates the map.
    """
    panels = {}

    for source_name, source in map.sources.items():
        if source_name not in map.filters:
            continue
        for filter_name, filter in map.filters[source_name].items():
            if isinstance(filter, RangeFilter):
                chart = mo.ui.altair_chart(
                    _range_chart(source, filter),
                    # bind names as defaults so each handler targets its own filter
                    on_change=lambda value, s=source_name, f=filter_name: _apply_range_change(map, s, f, value),
                )
                panels[f"{source_name} · {filter.column}"] = chart

    return mo.accordion(panels)


def _range_chart(source: Source, filter: RangeFilter):
    col = filter.column
    if source.columns[col]["data_type"] in DUCKDB_TIMESTAMP_TYPES:
        is_timestamp = True
    elif source.columns[col]["data_type"] in DUCKDB_NUMERIC_TYPES:
        is_timestamp = False
    else:
        raise ValueError("Trying to add a range filter on a non numeric / timestamp value...")

    histogram = source.columns[col]["histogram"]

    chart = (
        alt.Chart(histogram)
        .mark_bar()
        .encode(
            x=alt.X(
                field=col,
                type="temporal" if is_timestamp else "quantitative",
                title=None,
                axis=alt.Axis(values=[histogram[col].min(), histogram[col].max()]),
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
    )

    return chart.properties(height=50, width="container", config={"axis": {"grid": False}})
