import marimo as mo
import altair as alt
from config import DUCKDB_NUMERIC_TYPES, DUCKDB_TIMESTAMP_TYPES
from map_widget.update_handlers import set_range_filter

alt.renderers.set_embed_options(actions=False)


def handle_filter_change(map_widget, value_dict):

    for source_name in value_dict:
        source_config = map_widget.source_configs[source_name]
        for filter_name in value_dict[source_name]:
            filter_config = map_widget.filter_configs[source_name][filter_name]
            new_filter_options = value_dict[source_name][filter_name]

            # having an initial selection in the colormap isnt working, so handle this initial case here
            if new_filter_options["range_selector"].height == 0:
                range_lower = source_config['cols'][filter_config['col']]['min']
                range_upper = source_config['cols'][filter_config['col']]['max']
            else:
                range_lower = new_filter_options["range_selector"][filter_config["col"]].min()
                range_upper = new_filter_options["range_selector"][filter_config["col"]].max()

            if (range_lower != filter_config["range_lower"]) or (range_upper != filter_config["range_upper"]):

                set_range_filter(map_widget, source_name, filter_name, range_lower, range_upper)


def filter_options(map_widget):
    print("legend getting created!")
    filters_dict = {}

    for source in map_widget.source_configs:
        if source in map_widget.filter_configs:

            source_config = map_widget.source_configs[source]
            filters_dict[source] = {}

            for filter_name in map_widget.filter_configs[source]:

                filter_config = map_widget.filter_configs[source][filter_name]

                if filter_config["type"] == "range":
                    filter_dict = {"range_selector": range_selector(source_config, filter_config)}

                filters_dict[source][filter_name] = mo.ui.dictionary(filter_dict, label=filter_config["col"])

    return mo.ui.dictionary(
        {key: mo.ui.dictionary(filters_dict[key], label=key) for key in filters_dict},
        label="Layers",
        on_change=lambda value: handle_filter_change(map_widget, value),
    )


def range_selector(source_config, filter_config):

    if source_config['cols'][filter_config["col"]]["data_type"] in DUCKDB_TIMESTAMP_TYPES:
        is_timestamp = True
    elif source_config['cols'][filter_config["col"]]["data_type"] in DUCKDB_NUMERIC_TYPES:
        is_timestamp = False
    else:
        raise ValueError("Trying to add a range filter on a non numeric / timestamp value...")
    
    col = filter_config['col']
    histogram = source_config["cols"][col]["histogram"]
    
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
