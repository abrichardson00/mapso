import numpy as np
import matplotlib.colors as mcolors
from pypalettes import load_cmap
from abc import ABC
from maplibre.layer import Layer as MaplibreLayer
from map.sources.source import Source
from config import (
    COLORMAPS, 
    DUCKDB_NUMERIC_TYPES, 
    DUCKDB_GEOM_TYPES_TO_DEFAULT_LAYER, 
    DUCKDB_GEOM_TYPES_TO_POSSIBLE_LAYER_VIA_CENTROID, 
    LAYERS_SUPPORTING_COLOR_BY,
)


class Layer(ABC):

    def __init__(self, source: Source, name: str):

        self.source = source
        self.name = name
        self.maplibre_source_to_use = source.maplibre_source  # (Source also has 'maplibre_centroid_source' - see PointLayer)
        self.maplibre_layer_type = None

        # TODO: replace with a helper function that picks default column here
        colormap = COLORMAPS[0]
        if len(source.cols) > 0:
            color_by_col = sorted(list(source.cols.keys()))[0]
        else:
            color_by_col = None

        self.properties = { 
            'color' : {
                'value' : colormap,
                'by' : color_by_col,
                'to_maplibre_property' : self.make_maplibre_color_property  # (colormap, color_by_col)
            },
            'opacity' : {
                'value' : 0.8, 
                'by' : None, 
                'to_maplibre_property' : self.make_maplibre_opacity_property  # (0.8)
            }
        }

    def to_maplibre(self):
        return MaplibreLayer(
            id=self.name,
            type=self.maplibre_layer_type,
            source=self.maplibre_source_to_use,
            source_layer=self.source.name,
            paint={self.to_maplibre_property_name(p): self.properties[p]['to_maplibre_function']() for p in self.properties}
        )
    
    def to_maplibre_property_name(self, property): 
        return f"{self.maplibre_layer_type}-{property}"
    
    def update_property(self, property, value, by=None):
        self.properties[property]['value'] = value
        self.properties[property]['by'] = by

    def make_maplibre_color_property(self):
        """
        Some layer classes (e.g. Heatmap) will overwrite this method for 
        more specific color properties. Otherwise this base method applies
        for most layers.
        
        :param colormap: Description
        :param color_by_col: Description
        """
        colormap = self.properties['color']['value']
        color_by_col = self.properties['color']['by']

        color_property = mcolors.to_hex(load_cmap(colormap)(0), keep_alpha=False) 

        if color_by_col in self.source.cols:
            color_by_col_dict = self.source.cols[color_by_col]
        else:
            return color_property

        cmap = load_cmap(colormap)
        if color_by_col_dict['data_type'] == 'VARCHAR':
            paired_list = [
                [val, mcolors.to_hex(cmap(color_by_col_dict['colormap'][val]), keep_alpha=False)]
                for val in color_by_col_dict['distinct_values'] 
            ]
            color_property = [
                "match",
                ["get" , color_by_col]
            ] + [item for pair in paired_list for item in pair] + ['#000000']
        elif color_by_col_dict['data_type'] in DUCKDB_NUMERIC_TYPES and 'colormap' in color_by_col_dict:
            color_property = {
                "property" : color_by_col, 
                "stops": [ 
                    [float(val), mcolors.to_hex(cmap(color_by_col_dict['colormap'](val)), keep_alpha=False)]
                    for val in np.linspace(
                        color_by_col_dict['min'],
                        color_by_col_dict['max'],
                        10
                    )
                ]
            }

        return color_property

    def make_maplibre_opacity_property(self):
        return self.properties['opacity']['value']



def make_layer_config(source, layer_type, source_config, layer_configs, name=None):
    """
    In-place edit the provided layer_configs for this source to add a new layer of layer_type
    """

    if name is None or name == "":
        name = f"{source}_{layer_type}_layer"

    # if the name already exists, add _N suffix
    i = 1
    name_unadjusted = name
    while name in layer_configs:
        name = f"{name_unadjusted}_{i}"
        i += 1

    new_layer_config = {'type' : layer_type}  # {'layer' : layer}
    new_layer_config['colormap'] = COLORMAPS[0]

    # TODO: better auto-assigning of a color-by column
    if len(source_config['cols']) > 0:
        new_layer_config['color_by_col'] = sorted(list(source_config['cols'].keys()))[0]
    else: 
        new_layer_config['color_by_col'] = None

    new_layer_config[f'opacity'] = 0.8

    color_property = make_color_property(source_config, new_layer_config)

    new_layer_config[f'{layer_type}-color-property'] = color_property

    if layer_type in ['circle', 'heatmap']:
        new_layer_config['radius_by_col'] = 'n_geoms_aggregated'
        new_layer_config['radius'] = 4
        new_layer_config[f'{layer_type}-radius-property'] = make_radius_property(source_config, new_layer_config)
        
    if layer_type == 'heatmap':
        new_layer_config['weight_by_col'] = None
        new_layer_config['weight'] = 4
        new_layer_config['heatmap-weight-property'] = make_heatmap_weight_property(source_config, new_layer_config)
        

    if layer_type == 'line':
        new_layer_config['width_by_col'] = None
        new_layer_config['width'] = 4
        new_layer_config['line-width-property'] = make_line_width_property(source_config, new_layer_config)

    print(new_layer_config)
    return name, new_layer_config


# TODO: 3 functions below are almost copies, refactor?

def make_radius_property(source_config, layer_config):

    if layer_config['radius_by_col'] not in source_config['cols']:
        return layer_config['radius']

    min_value = source_config['cols'][layer_config['radius_by_col']]['min']
    max_value = source_config['cols'][layer_config['radius_by_col']]['max']

    if min_value is None or max_value is None:
        return layer_config['radius']
    elif max_value - min_value < 0.00000001:
        return layer_config['radius']

    paired_list = [
        [float(val), float(((val - min_value) / (max_value - min_value)) * layer_config['radius'])]
        for val in np.linspace(
            min_value,
            max_value,
            10
        )
    ]

    return [
        'interpolate', 
        ['linear'],
        ['get', layer_config['radius_by_col']]
    ] + [item for pair in paired_list for item in pair]


def make_heatmap_weight_property(source_config, layer_config):

    if layer_config['weight_by_col'] not in source_config['cols']:
        return layer_config['weight']

    min_value = source_config['cols'][layer_config['weight_by_col']]['min']
    max_value = source_config['cols'][layer_config['weight_by_col']]['max']

    if min_value is None or max_value is None:
        return layer_config['weight']
    elif max_value - min_value < 0.00000001:
        return layer_config['weight']

    paired_list = [
        [float(val), float(((val - min_value) / (max_value - min_value)) * layer_config['weight'])]
        for val in np.linspace(
            min_value,
            max_value,
            10
        )
    ]

    return [
        'interpolate', 
        ['linear'],
        ['get', layer_config['weight_by_col']]
    ] + [item for pair in paired_list for item in pair]


def make_line_width_property(source_config, layer_config):

    if layer_config['width_by_col'] not in source_config['cols']:
        return layer_config['width']
    
    min_value = source_config['cols'][layer_config['width_by_col']]['min']
    max_value = source_config['cols'][layer_config['width_by_col']]['max']

    if min_value is None or max_value is None:
        return layer_config['width']
    elif max_value - min_value < 0.00000001:
        return layer_config['width']
 
    paired_list = [
        [float(val), float(((val - min_value) / (max_value - min_value)) * layer_config['width'])]
        for val in np.linspace(
            min_value,
            max_value,
            10
        )
    ]

    return [
        'interpolate', 
        ['linear'],
        ['get', layer_config['width_by_col']]
    ] + [item for pair in paired_list for item in pair]


def make_color_property(source_config, layer_config):

    if layer_config['type'] == 'heatmap':
        cmap = load_cmap(layer_config['colormap'])

        def set_color_alpha(color, val):
            color = (color[0], color[1], color[2], val)
            return color

        paired_list = [
            [float(val), mcolors.to_hex(set_color_alpha(cmap(val), val), keep_alpha=True)]
            for val in np.linspace(0, 1, 10, endpoint=True)
        ]
        color_property = [
            'interpolate',
            ['linear'],
            ['heatmap-density']  # ['*', ['get', color_by_col], ['get', 'n_geoms_aggregated'] if color_by_col != 'n_geoms_aggregated' else 1, ['heatmap-density']]
        ] + [
            item for pair in paired_list for item in pair
        ]
        return color_property

    # Remaining layer types all get handled with this:

    color_property = mcolors.to_hex(load_cmap(layer_config['colormap'])(0), keep_alpha=False) 

    cols = source_config['cols']
    color_by_col = layer_config['color_by_col']
    color_by_col_dict = None
    if color_by_col in cols:
        color_by_col_dict = cols[layer_config['color_by_col']]
    if color_by_col_dict is None:
        return color_property

    if layer_config['type'] in LAYERS_SUPPORTING_COLOR_BY:

        cmap = load_cmap(layer_config['colormap'])
        if color_by_col_dict['data_type'] == 'VARCHAR':
            paired_list = [
                [val, mcolors.to_hex(cmap(color_by_col_dict['colormap'][val]), keep_alpha=False)]
                for val in color_by_col_dict['distinct_values'] 
            ]
            color_property = [
                "match",
                ["get" , color_by_col]
            ] + [item for pair in paired_list for item in pair] + ['#000000']
        elif color_by_col_dict['data_type'] in DUCKDB_NUMERIC_TYPES and 'colormap' in color_by_col_dict:
            color_property = {
                "property" : color_by_col, 
                "stops": [  # or steps?
                    [float(val), mcolors.to_hex(cmap(color_by_col_dict['colormap'](val)), keep_alpha=False)]
                    for val in np.linspace(
                        color_by_col_dict['min'],
                        color_by_col_dict['max'],
                        10
                    )
                ]
            }

    return color_property


def detect_layer_type(source_config: dict) -> str:
    most_common_geom_type = max(source_config['geom_types'], key=source_config['geom_types'].get)
    return DUCKDB_GEOM_TYPES_TO_DEFAULT_LAYER[most_common_geom_type]


def possible_layer_types(source_config: dict) -> list[str]:
    possible_types = []
    for g in list(source_config['geom_types']):
        possible_types += DUCKDB_GEOM_TYPES_TO_POSSIBLE_LAYER_VIA_CENTROID[g]  
    possible_types = sorted(list(set(possible_types)))

    default_type = detect_layer_type(source_config)
    if default_type in possible_types:
        possible_types.remove(default_type)
        return [default_type] + possible_types
    return possible_types
