import numpy as np
from map_widget.layer import make_color_property, make_radius_property, make_line_width_property, make_heatmap_weight_property
from map_widget.filter import make_range_filter_property


def handle_click_update(map_widget, new_lng, new_lat):
    pass


def handle_bounds_update(map_widget, new_bounds_wkt, zoom):
    # map_widget.data_in_bounds = {'yo' : np.random.rand()}

    map_widget.data_in_bounds = {}
    for source in map_widget.selectable_sources:
        table_to_fetch = map_widget.tile_server.table_to_fetch(source, zoom)
        with map_widget.tile_server.connect() as con:
            print(f"fetching {source} within {new_bounds_wkt}")
            result = con.sql(f"""
                SELECT 
                    * EXCLUDE (geom, centroid), 
                    ST_AsText(ST_Intersection(geom, ST_GeomFromText('{new_bounds_wkt}'))) AS geom,
                    ST_AsText(ST_Intersection(geom, ST_GeomFromText('{new_bounds_wkt}'))) AS centroid
                FROM {table_to_fetch} 
                WHERE ST_Intersects(geom, ST_GeomFromText('{new_bounds_wkt}')) """).pl()  # .execute()
            map_widget.data_in_bounds[source] = result

    # print(map_widget.widget.current_view_data)


def handle_selection_update(map_widget):
    pass


def apply_colormap(map_widget, source, layer, colormap, color_by_col):
    layer_type = map_widget.layer_configs[source][layer]['type']
    map_widget.layer_configs[source][layer]['colormap'] = colormap
    map_widget.layer_configs[source][layer]['color_by_col'] = color_by_col
    color_property = make_color_property(map_widget.source_configs[source], map_widget.layer_configs[source][layer])
    map_widget.layer_configs[source][layer][f'{layer_type}-color-property'] = color_property
    print(f"color by col = {map_widget.layer_configs[source][layer]['color_by_col']}")
    print(f"setting {map_widget.layer_configs[source][layer]['type']}-color = {color_property}")

    map_widget.m.set_paint_property(layer, f"{layer_type}-color", color_property)


def set_opacity(map_widget, source, layer, opacity):
    print(f"{map_widget.layer_configs[source][layer]['type']}, {layer}, {source}")
    map_widget.layer_configs[source][layer]['opacity'] = opacity
    map_widget.m.set_paint_property(layer, f"{map_widget.layer_configs[source][layer]['type']}-opacity", opacity)


def set_radius(map_widget, source, layer, radius, radius_by_col):
    map_widget.layer_configs[source][layer]['radius'] = radius
    map_widget.layer_configs[source][layer]['radius_by_col'] = radius_by_col
    radius_property = make_radius_property(map_widget.source_configs[source], map_widget.layer_configs[source][layer])
    layer_type = map_widget.layer_configs[source][layer]['type']
    map_widget.layer_configs[source][layer][f'{layer_type}-radius-property'] = radius_property
    print(map_widget.layer_configs[source][layer])
    map_widget.m.set_paint_property(layer, f'{layer_type}-radius', radius_property)


def set_heatmap_weight(map_widget, source, layer, weight, weight_by_col):
    map_widget.layer_configs[source][layer]['weight'] = weight
    map_widget.layer_configs[source][layer]['weight_by_col'] = weight_by_col
    heatmap_weight_property = make_heatmap_weight_property(map_widget.source_configs[source], map_widget.layer_configs[source][layer])
    map_widget.layer_configs[source][layer]['heatmap-weight-property'] = heatmap_weight_property
    print(map_widget.layer_configs[source][layer])
    map_widget.m.set_paint_property(layer, 'heatmap-weight', heatmap_weight_property)


def set_line_width(map_widget, source, layer, width, width_by_col):
    map_widget.layer_configs[source][layer]['width'] = width
    map_widget.layer_configs[source][layer]['width_by_col'] = width_by_col
    width_property = make_line_width_property(map_widget.source_configs[source], map_widget.layer_configs[source][layer])
    map_widget.layer_configs[source][layer]['line-width-property'] = width_property
    map_widget.m.set_paint_property(layer, 'line-width', width_property)


def set_range_filter(map_widget, source, filter_name, range_lower, range_upper):
    map_widget.filter_configs[source][filter_name]['range_lower'] = range_lower
    map_widget.filter_configs[source][filter_name]['range_upper'] = range_upper
    filter_property = make_range_filter_property(map_widget.source_configs[source], map_widget.filter_configs[source][filter_name])    
    map_widget.filter_configs[source][filter_name]['filter-property'] = filter_property
    for layer in map_widget.layer_configs[source]:
        map_widget.m.set_filter(layer, filter_property)

    
