import marimo as mo
import polars as pl
# from map_widget.map_widget import MapWidget
from map_widget.update_handlers import apply_colormap, set_opacity, set_radius, set_heatmap_weight, set_line_width
from config import COLORMAPS, LAYER_TYPES
from map_widget.helpers import render_cmap_png


def color_dropdown():

    images = [mo.image(render_cmap_png(cmap_name)) for cmap_name in COLORMAPS]
    cmap_df = pl.DataFrame({"colormap": images, "name": COLORMAPS})
    color_table = mo.ui.table(
        cmap_df,
        selection="single",
        initial_selection=[0],
        show_data_types=False,
        show_column_summaries=False,
        show_download=False
    )

    return color_table


def color_by_dropdown(source_config, layer_config):

    color_by_dropdown = mo.ui.dropdown(
        sorted([key for key in source_config['cols']]), 
        value=layer_config['color_by_col'],
        allow_select_none=True
    )
    return color_by_dropdown


def radius_by_dropdown(source_config, layer_config):
    return mo.ui.dropdown(
        sorted([key for key in source_config['cols']]), 
        value=layer_config['radius_by_col'],
        allow_select_none=True
    )


def weight_by_dropdown(source_config, layer_config):
    return mo.ui.dropdown(
        sorted([key for key in source_config['cols']]), 
        value=layer_config['weight_by_col'],
        allow_select_none=True
    )


def width_by_dropdown(source_config, layer_config):
    return mo.ui.dropdown(
        sorted([key for key in source_config['cols']]), 
        value=layer_config['width_by_col'],
        allow_select_none=True
    )


def opacity_slider():
    return mo.ui.slider(0, 1, step=0.05, value=0.8)

   
def layer_type_dropdown(map_widget, source, layer):
    return mo.ui.dropdown(
        map_widget.source_configs[source]['possible_layer_types'], 
        value=map_widget.layer_configs[source][layer]['type'],
        on_change=lambda value: map_widget.update_layer_type(source, layer, value)
    )


def handle_layer_options_change(map_widget, value_dict):

    for source in value_dict:
        for layer in value_dict[source]:
            layer_config = map_widget.layer_configs[source][layer]
            layer_options = value_dict[source][layer]

            # having an initial selection in the colormap isnt working, so handle this initial case here
            if layer_options['color'].height == 0:
                selected_colormap = layer_config['colormap']
            else: 
                selected_colormap = layer_options['color']["name"].item(0)

            # color and opacity info always in layer_option - for every layer type
            if selected_colormap != layer_config['colormap'] \
               or layer_options['color_by_col'] != layer_config['color_by_col']:

                apply_colormap(
                    map_widget, 
                    source, 
                    layer, 
                    colormap=selected_colormap, 
                    color_by_col=layer_options['color_by_col'])          

            if layer_options['opacity'] != layer_config['opacity']:
                set_opacity(map_widget, source, layer, layer_options['opacity'])

            # all of these aren't necessarily in the layer_option - depends on the layer type
            if 'radius' in layer_options:
                if layer_options['radius'] != layer_config['radius']:
                    set_radius(map_widget, source, layer, layer_options['radius'], layer_config['radius_by_col'])
        
            if 'radius_by_col' in layer_options:
                if layer_options['radius_by_col'] != layer_config['radius_by_col']:
                    set_radius(map_widget, source, layer, layer_config['radius'], layer_options['radius_by_col'])

            if 'weight' in layer_options:
                if layer_options['weight'] != layer_config['weight']:
                    set_heatmap_weight(map_widget, source, layer, layer_options['weight'], layer_config['weight_by_col'])
        
            if 'weight_by_col' in layer_options:
                if layer_options['weight_by_col'] != layer_config['weight_by_col']:
                    set_heatmap_weight(map_widget, source, layer, layer_config['weight'], layer_options['weight_by_col'])

            if 'width' in layer_options:
                if layer_options['width'] != layer_config['width']:
                    set_line_width(map_widget, source, layer, layer_options['width'], layer_config['width_by_col'])
        
            if 'width_by_col' in layer_options:
                if layer_options['width_by_col'] != layer_config['width_by_col']:
                    set_line_width(map_widget, source, layer, layer_config['width'], layer_options['width_by_col'])

            if 'height' in layer_options:
                ...

            if 'height_by_col' in layer_options:
                ...
            

def layer_options(map_widget):
    print("layer_options getting created!")
    layer_options_dict = {}

    for source in map_widget.source_configs:
        if source in map_widget.layer_configs:

            source_config = map_widget.source_configs[source]
            layer_options_dict[source] = {}

            for layer in map_widget.layer_configs[source]:

                layer_config = map_widget.layer_configs[source][layer]

                layer_dict = {"color": color_dropdown()}

                if layer_config['type'] == 'heatmap':
                    layer_dict["color_by_col"] = mo.ui.dropdown(['heatmap-density'], value='heatmap-density', allow_select_none=False)
                else:
                    layer_dict["color_by_col"] = color_by_dropdown(source_config, layer_config)

                layer_dict["opacity"] = opacity_slider()

                if layer_config['type'] in ('circle', 'heatmap'):
                    layer_dict['radius_by_col'] = radius_by_dropdown(source_config, layer_config)
                    layer_dict['radius'] = mo.ui.slider(0.1, 20, step=0.1, value=layer_config['radius'])

                if layer_config['type'] == 'heatmap':
                    layer_dict['weight_by_col'] = weight_by_dropdown(source_config, layer_config)
                    layer_dict['weight'] = mo.ui.slider(0.001, 4, step=0.001, value=layer_config['weight'])

                if layer_config['type'] == 'line':
                    layer_dict['width_by_col'] = width_by_dropdown(source_config, layer_config)
                    layer_dict['width'] = mo.ui.slider(0.1, 10, step=0.1, value=layer_config['width'])

                layer_options_dict[source][layer] = mo.ui.dictionary(layer_dict, label=layer_config['type'])

    return mo.ui.dictionary({
            key: mo.ui.dictionary(
            layer_options_dict[key],
            label=key
        ) for key in layer_options_dict}, 
        label='Layers',
        on_change=lambda value: handle_layer_options_change(map_widget, value))  # [layer_options_dict[key] for key in layer_options_dict])