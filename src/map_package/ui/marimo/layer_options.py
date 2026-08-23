import marimo as mo
import polars as pl
from map_package.map.config import COLORMAPS
from map_package.map.helpers import render_cmap_png
from map_package.map.layers import Layer, HeatmapLayer, LineLayer, CircleLayer, TextLayer
from map_package.map.sources import Source
from map_package.map import Map
from map_package.logs import LOGGER


def color_dropdown():

    images = [mo.image(render_cmap_png(cmap_name)) for cmap_name in COLORMAPS]
    cmap_df = pl.DataFrame({"colormap": images, "name": COLORMAPS})
    color_table = mo.ui.table(
        cmap_df,
        selection="single",
        initial_selection=[0],
        show_data_types=False,
        show_column_summaries=False,
        show_download=False,
    )

    return color_table


def field_dropdown(source: Source, layer: Layer):
    return mo.ui.dropdown(
        sorted([key for key in source.columns]), value=layer.properties["field"]["value"], allow_select_none=True
    )


def column_dropdown(source: Source, layer: Layer, property: str, allow_select_none: bool = True):

    value = layer.properties[property]["by"]
    if value not in source.columns:
        value = None
        allow_select_none = True

    return mo.ui.dropdown(sorted([key for key in source.columns]), value=value, allow_select_none=allow_select_none)


def opacity_slider():
    return mo.ui.slider(0, 1, step=0.05, value=0.4)


def handle_layer_options_change(map: Map, value_dict):

    for source_name in value_dict:
        for layer_name in value_dict[source_name]:

            # source: Source = map.sources[source_name]
            layer: Layer = map.layers[source_name][layer_name]
            layer_options = value_dict[source_name][layer_name]

            # having an initial selection in the colormap isnt working, so handle this initial case here
            if layer_options["color"].height == 0:
                selected_colormap = layer.properties["color"]["value"]
            else:
                selected_colormap = layer_options["color"]["name"].item(0)

            # color and opacity info always in layer_option - for every layer type
            if (
                selected_colormap != layer.properties["color"]["value"]
                or layer_options["color_by_col"] != layer.properties["color"]["by"]
            ):
                map._update_layer_property(
                    source_name, layer_name, "color", selected_colormap, layer_options["color_by_col"]
                )

            if layer_options["opacity"] != layer.properties["opacity"]["value"]:
                # set_opacity(map, source, layer, layer_options['opacity'])
                map._update_layer_property(source_name, layer_name, "opacity", layer_options["opacity"])

            # all of these aren't necessarily in the layer_option - depends on the layer type
            if "radius" in layer_options:
                if layer_options["radius"] != layer.properties["radius"]["value"]:
                    # set_radius(map, source, layer, layer_options['radius'], layer_config['radius_by_col'])
                    map._update_layer_property(
                        source_name, layer_name, "radius", layer_options["radius"], layer.properties["radius"]["by"]
                    )

            if "radius_by_col" in layer_options:
                if layer_options["radius_by_col"] != layer.properties["radius"]["by"]:
                    # set_radius(map, source, layer, layer_config['radius'], layer_options['radius_by_col'])
                    map._update_layer_property(
                        source_name,
                        layer_name,
                        "radius",
                        layer.properties["radius"]["value"],
                        layer_options["radius_by_col"],
                    )

            if "weight" in layer_options:
                if layer_options["weight"] != layer.properties["weight"]["value"]:
                    # set_heatmap_weight(map, source, layer, layer_options['weight'], layer_config['weight_by_col'])
                    map._update_layer_property(
                        source_name, layer_name, "weight", layer_options["weight"], layer.properties["weight"]["by"]
                    )

            if "weight_by_col" in layer_options:
                if layer_options["weight_by_col"] != layer.properties["weight"]["by"]:
                    # set_heatmap_weight(map, source, layer, layer_config['weight'], layer_options['weight_by_col'])
                    map._update_layer_property(
                        source_name,
                        layer_name,
                        "weight",
                        layer.properties["weight"]["value"],
                        layer_options["weight_by_col"],
                    )

            if "width" in layer_options:
                if layer_options["width"] != layer.properties["width"]["value"]:
                    # set_line_width(map, source, layer, layer_options['width'], layer_config['width_by_col'])
                    map._update_layer_property(
                        source_name, layer_name, "width", layer_options["width"], layer.properties["width"]["by"]
                    )

            if "width_by_col" in layer_options:
                if layer_options["width_by_col"] != layer.properties["width"]["by"]:
                    # set_line_width(map, source, layer, layer_config['width'], layer_options['width_by_col'])
                    map._update_layer_property(
                        source_name,
                        layer_name,
                        "width",
                        layer.properties["width"]["value"],
                        layer_options["width_by_col"],
                    )

            if "height" in layer_options:
                ...

            if "height_by_col" in layer_options:
                ...

            if "field" in layer_options:
                if layer_options["field"] != layer.properties["field"]["by"]:
                    map._update_layer_property(
                        source_name, layer_name, "field", layer.properties["field"]["value"], layer_options["field"]
                    )

            if "size" in layer_options:
                if layer_options["size"] != layer.properties["size"]["value"]:
                    map._update_layer_property(
                        source_name, layer_name, "size", layer_options["size"], layer.properties["size"]["by"]
                    )

            if "size_by_col" in layer_options:
                if layer_options["size_by_col"] != layer.properties["size"]["by"]:
                    map._update_layer_property(
                        source_name, layer_name, "size", layer.properties["size"]["value"], layer_options["size_by_col"]
                    )

            if "max_width" in layer_options:
                if layer_options["max_width"] != layer.properties["max-width"]["value"]:
                    map._update_layer_property(
                        source_name,
                        layer_name,
                        "max-width",
                        layer_options["max_width"],
                        layer.properties["max-width"]["by"],
                    )

            if "max_width_by_col" in layer_options:
                if layer_options["max_width_by_col"] != layer.properties["max-width"]["by"]:
                    map._update_layer_property(
                        source_name,
                        layer_name,
                        "max-width",
                        layer.properties["max-width"]["value"],
                        layer_options["max_width_by_col"],
                    )


def layer_options(map: Map) -> mo.ui.dictionary:
    LOGGER.debug("creating layer options")
    layer_options_dict = {}

    for source_name, source in map.sources.items():
        if source_name in map.layers:

            layer_options_dict[source_name] = {}

            for layer_name, layer in map.layers[source_name].items():

                layer_dict = {"color": color_dropdown()}

                if isinstance(layer, HeatmapLayer):
                    layer_dict["color_by_col"] = mo.ui.dropdown(
                        ["heatmap-density"], value="heatmap-density", allow_select_none=False
                    )
                else:
                    layer_dict["color_by_col"] = column_dropdown(source, layer, "color", allow_select_none=True)

                layer_dict["opacity"] = opacity_slider()

                if isinstance(layer, CircleLayer) or isinstance(layer, HeatmapLayer):
                    layer_dict["radius_by_col"] = column_dropdown(source, layer, "radius", allow_select_none=True)
                    layer_dict["radius"] = mo.ui.slider(0.1, 20, step=0.1, value=layer.properties["radius"]["value"])

                if isinstance(layer, HeatmapLayer):
                    layer_dict["weight_by_col"] = column_dropdown(source, layer, "weight", allow_select_none=True)
                    layer_dict["weight"] = mo.ui.slider(0.001, 4, step=0.001, value=layer.properties["weight"]["value"])

                if isinstance(layer, TextLayer):
                    layer_dict["field"] = field_dropdown(source, layer)
                    layer_dict["size_by_col"] = column_dropdown(source, layer, "size", allow_select_none=True)
                    layer_dict["size"] = mo.ui.slider(4, 50, step=1, value=layer.properties["size"]["value"])
                    layer_dict["max_width_by_col"] = column_dropdown(source, layer, "max-width", allow_select_none=True)
                    layer_dict["max_width"] = mo.ui.slider(4, 50, step=1, value=layer.properties["max-width"]["value"])

                if isinstance(layer, LineLayer):
                    layer_dict["width_by_col"] = column_dropdown(source, layer, "width", allow_select_none=True)
                    layer_dict["width"] = mo.ui.slider(0.1, 10, step=0.1, value=layer.properties["width"]["value"])

                layer_options_dict[source_name][layer_name] = mo.ui.dictionary(
                    layer_dict, label=layer.maplibre_layer_name
                )

    return mo.ui.dictionary(
        {key: mo.ui.dictionary(layer_options_dict[key], label=key) for key in layer_options_dict},
        label="Layers",
        on_change=lambda value: handle_layer_options_change(map, value),
    )
