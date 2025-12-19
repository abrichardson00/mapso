import marimo as mo
import polars as pl
from maplibre import Layer, LayerType, MapOptions
from maplibre.basemaps import Carto
from maplibre.controls import Marker, MarkerOptions
from maplibre.controls import FullscreenControl
from maplibre.ipywidget import MapWidget as MaplibreMap
from maplibre.sources import GeoJSONSource, VectorTileSource
import numpy as np
from time import sleep

from duckdb_tile_server.duckdb_tile_server import DuckDBTileServer
from map.layer import make_layer_config, detect_layer_type, possible_layer_types
from map_widget.filter import make_filter_config
from map_widget.update_handlers import handle_click_update, handle_bounds_update
from map_widget.helpers import render_cmap_png, maplibre_bounds_to_wkt, remove_multi_from_geom_type
from map_widget.components.layer_options import color_dropdown, color_by_dropdown, layer_options
from map_widget.components.filter_options import filter_options

from map.config import LAYER_TYPES_DICT, FILTER_TYPES_DICT
from map.sources.source import Source
from map.sources.static_source import StaticSource
from map.layers.layer import Layer


class Map:
    """
    A map widget
    """

    def __init__(self):

        self.widget = None
        self.sources: dict[str, Source] = {}  # STATIC, generated when data uploaded
        self.layers: dict[str, dict[str, Layer]] = {}  # DYNAMIC, changed by the UI
        self.filters = {}

        self.selectable_sources = ['population']
        self.data_in_bounds = {}
        # self.get_legend, self.set_legend = mo.state({})

        # self.get_prev_drawn_items, self.set_prev_drawn_items = mo.state({})

        self.tile_server: DuckDBTileServer = DuckDBTileServer()

    def add_data(self, name: str, df: pl.DataFrame):

        self.tile_server.add_data(name, df)

        self.sources[name] = StaticSource(self.tile_server, name)

        if name not in self.layers:
            self.layers[name] = {}

        if name not in self.filter_configs:
            self.filter_configs[name] = {}

    def add_layer(self, source_name, layer_type, layer_name=None):

            
        if layer_name is None or layer_name == "":
            layer_name = f"{source_name}_{layer_type}_layer"

        # if the name already exists, add _N suffix
        i = 1
        name_unadjusted = layer_name
        while layer_name in self.layers[source_name]:
            layer_name = f"{name_unadjusted}_{i}"
            i += 1

        layer = LAYER_TYPES_DICT[layer_type](self.sources[source_name], layer_name)

        self.layers[source_name][layer_name] = layer

    def add_filter(self, source_name, col, filter_name=None, filter_type=None, filter_config=None):
        
        if filter_type is None: 
            if 'default_filter_type' in self.sources[source_name].columns[col]:
                filter_type = self.sources[source_name].columns[col]['default_filter_type']
            else: 
                raise ValueError(f"No filter type provided, and no default_filter_type inferred for {source_name}")

        if filter_name is None or filter_name == "":
            filter_name = f"{source_name}_{filter_type}_filter"

        # if the name already exists, add _N suffix
        i = 1
        name_unadjusted = filter_name
        while filter_name in self.filters:
            filter_name = f"{name_unadjusted}_{i}"
            i += 1

        filter = FILTER_TYPES_DICT[filter_type](self.sources[source_name], col, filter_name)
        self.filters[source_name][filter_name] = filter

        
    def create_maplibre_map(self):

        self.m: MaplibreMap = MaplibreMap(
            MapOptions(
                style=Carto.DARK_MATTER_NOLABELS if mo.app_meta().theme == 'dark' else Carto.VOYAGER_NOLABELS
            ), 
            height=500
        )
        self.m.set_projection(type="vertical-perspective")
        self.m.add_control(FullscreenControl())
        self.m.add_mapbox_draw()

        for source_name, source in self.sources.items():
            self.m.add_source(source.name, source.maplibre_source)
            self.m.add_source(source.centroid_name, source.maplibre_centroid_source)
            for layer in self.layers[source_name].values():
                self.m.add_layer(
                    layer.to_maplibre()
                )

    def update_layer_property(self, source_name, layer_name, property, value, by=None):
        layer = self.layers[source_name][layer_name]
        layer.update_property(property, value, by)
        self.m.set_paint_property(
            layer_name, 
            layer.to_maplibre_property_name(property), 
            layer.properties[property]['to_maplibre_property']()
        )

    def update_filter_property(self, source_name, filter_name, filter_properties: dict):
        self.filters[source_name][filter_name].update_properties(filter_properties)

        for filter_name in self.filters[source_name]:
            for layer_name in self.layers[source_name]:
                # TODO: handle multiple filters per source here too
                self.m.set_filter(
                    layer_name, 
                    self.filters[source_name][filter_name].to_maplibre_property()
                )

    def get_data_in_bounds(self, widget_value, source: str = None):
        if source is not None and source in self.data_in_bounds: 
            return self.data_in_bounds[source]
        else:
            return self.data_in_bounds

    def show(self):

        self.create_maplibre_map()
        return self.m
