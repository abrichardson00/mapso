import marimo as mo
import altair as alt
from config import DUCKDB_NUMERIC_TYPES, DUCKDB_TIMESTAMP_TYPES
from map.map import Map
from map.sources.source import Source
from map.filters.range_filter import RangeFilter

alt.renderers.set_embed_options(actions=False)


def handle_filter_option_changes(map: Map, value_dict):

    for source_name in value_dict:
        source = map.sources[source_name]
        for filter_name in value_dict[source_name]:
            filter = map.filters[source_name][filter_name]
            new_filter_options = value_dict[source_name][filter_name]

            # having an initial selection in the colormap isnt working, so handle this initial case here
            if new_filter_options["range_selector"].height == 0:
                range_lower = source.columns[filter.column]['min']
                range_upper = source.columns[filter.column]['max']
            else:
                range_lower = new_filter_options["range_selector"][filter.column].min()
                range_upper = new_filter_options["range_selector"][filter.column].max()

            if (range_lower != filter.range_lower) or (range_upper != filter.range_upper):
                map.update_filter_property(source_name, filter_name, {'range_lower' : range_lower, 'range_upper' : range_upper})
                # set_range_filter(map_widget, source_name, filter_name, range_lower, range_upper)


def filter_options(map: Map):
    filters_components = {}

    for source_name, source in map.sources.items():
        if source_name in map.filters:
            filters_components[source_name] = {}
            for filter_name, filter in map.filters[source_name].items():
                filter_component = {}
                if isinstance(filter, RangeFilter):
                    filter_component = {"range_selector": range_selector(source, filter)}

                filters_components[source_name][filter_name] = mo.ui.dictionary(filter_component, label=filter.column)

    return mo.ui.dictionary(
        {key: mo.ui.dictionary(filters_components[key], label=key) for key in filters_components},
        label="Layers",
        on_change=lambda value: handle_filter_option_changes(map, value),
    )


def range_selector(source: Source, filter: RangeFilter):

    col = filter.column
    if source.columns[col]["data_type"] in DUCKDB_TIMESTAMP_TYPES:
        is_timestamp = True
    elif  source.columns[col]["data_type"] in DUCKDB_NUMERIC_TYPES:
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
                axis=alt.Axis(values=[histogram[col].min(), histogram[col].max()])),
            y=alt.Y(
                field="count", 
                stack=False, 
                aggregate="sum", 
                title=None, 
                axis=None
            ),
            tooltip=[alt.Tooltip(field=col), alt.Tooltip(field="count")],
        )
    )

    chart = chart.properties(height=50, width="container", config={"axis": {"grid": False}})
    return mo.ui.altair_chart(chart)
