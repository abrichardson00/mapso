import numpy as np
from maplibre import LayerType

from mapso.map.layers.layer import Layer
from mapso.map.sources import Source


class TextLayer(Layer):
    
    def __init__(self, source: Source, name: str):
        super().__init__(source, name)
        
        self.maplibre_source = source.maplibre_centroid_source
        self.use_centroid = True

        self.maplibre_layer_name = 'text'
        self.maplibre_layer_type = LayerType.SYMBOL

        self.properties['field'] = {
            'value' : None,
            'by' : 'n_geoms_aggregated', 
            'to_maplibre_property' : self.make_maplibre_text_field_property,
            'is_layout_property' : True
        }

        self.properties['size'] = {
            'value' : 16,
            'by' : None, 
            'to_maplibre_property' : self.make_maplibre_text_size_property,
            'is_layout_property' : True
        }

        # where the label sits relative to its point (ems; +y is down, so (0, 1) puts it
        # below), and an outline that keeps it readable over any basemap
        self.properties['offset'] = {
            'value' : [0, 0],
            'by' : None,
            'to_maplibre_property' : lambda offset, _by: [float(v) for v in offset],
            'is_layout_property' : True
        }

        self.properties['anchor'] = {
            'value' : 'center',
            'by' : None,
            'to_maplibre_property' : lambda anchor, _by: anchor,
            'is_layout_property' : True
        }

        self.properties['halo-color'] = {
            'value' : 'rgba(0, 0, 0, 0)',
            'by' : None,
            'to_maplibre_property' : lambda color, _by: color,
        }

        self.properties['halo-width'] = {
            'value' : 0,
            'by' : None,
            'to_maplibre_property' : lambda width, _by: width,
        }

        self.properties['max-width'] = {
            'value' : 10,
            'by' : None, 
            'to_maplibre_property' : self.make_maplibre_text_max_width_property,
            'is_layout_property' : True
        }

    def make_maplibre_text_field_property(self, text, text_by_col) -> list | str:
        # label by the column even when the source's stats don't list it (a dynamic
        # source's first set_data may be empty, and an empty frame's scan skips columns
        # without values): a feature lacking it just draws no label, while a null
        # text-field makes MapLibre reject the whole layer - and every later update of it
        # then fails with "non-existing layer"
        if text_by_col is not None:
            return ['get', text_by_col]
        return "" if text is None else text
    
    def make_maplibre_text_size_property(self, size, size_by_col) -> list:
        
        if size_by_col not in self.source.columns:
            return size

        min_value = self.source.columns[size_by_col]['min']
        max_value = self.source.columns[size_by_col]['max']

        if min_value is None or max_value is None:
            return size
        elif max_value - min_value < 0.00000001:
            return size

        # 60% of the base value at the column's min, 140% at its max (ten stops: a count
        # taken from the max left a column whose max is below 1 with none)
        paired_list = [
            [float(val), float(round((0.6 + 0.8 * (val - min_value) / (max_value - min_value)) * size, 2))]
            for val in np.linspace(min_value, max_value, 10)
        ]

        return [
            'interpolate', 
            ['linear'],
            ['get', size_by_col]
        ] + [
            item for pair in paired_list for item in pair
        ]

    def make_maplibre_text_max_width_property(self, max_width, max_width_by_col) -> list:
        
        if max_width_by_col not in self.source.columns:
            return max_width

        min_value = self.source.columns[max_width_by_col]['min']
        max_value = self.source.columns[max_width_by_col]['max']

        if min_value is None or max_value is None:
            return max_width
        elif max_value - min_value < 0.00000001:
            return max_width

        # 60% of the base value at the column's min, 140% at its max (ten stops: a count
        # taken from the max left a column whose max is below 1 with none)
        paired_list = [
            [float(val), float(round((0.6 + 0.8 * (val - min_value) / (max_value - min_value)) * max_width, 2))]
            for val in np.linspace(min_value, max_value, 10)
        ]

        return [
            'interpolate', 
            ['linear'],
            ['get', max_width_by_col]
        ] + [
            item for pair in paired_list for item in pair
        ]

    
