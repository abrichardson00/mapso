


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
from config import COLORMAPS, LAYER_TYPES_DICT, LAYER_TYPES, DUCKDB_NUMERIC_TYPES, DUCKDB_TIMESTAMP_TYPES
from map_widget.components.layer_options import color_dropdown, color_by_dropdown, layer_options
from map_widget.components.filter_options import filter_options

from map.map_base import MapBase

class MarimoMap(MapBase):
    """
    A map widget
    """

    def __init__(self):
        super().__init__()

        self.widget = None


    def get_data_in_bounds(self, widget_value, source: str = None):
        if source is not None and source in self.data_in_bounds: 
            return self.data_in_bounds[source]
        else:
            return self.data_in_bounds

    def add_test_marker(self):
        lon = np.random.rand() * 50
        lat = np.random.rand() * 50
        self.m.add_marker(Marker(
            lng_lat=(lon, lat),
            options=MarkerOptions(color='red'),
        ))

    def show(self):

        # with mo.capture_stderr() as buffer:
        #   print(buffer.getvalue())
        # mo.output.clear()

        self.create_maplibre_map()

        self.widget = mo.ui.anywidget(self.m)
        self.widget.observe(self.handle_update, names=["view_state", "clicked"])

        # mo.output.replace(self.widget)
        return self.widget 
    
    def layer_options(self):
        return layer_options(self)
    
    def filter_options(self):
        return filter_options(self)
    

    def handle_update(self, widget_state):
        """
        Gets called automatically by the widget via self.widget.observe(self.handle_update, names=['view_state'])
        """
        if widget_state["type"] == "change" and widget_state["name"] == "view_state":
            new_bounds_wkt = maplibre_bounds_to_wkt(widget_state["new"]["bounds"])

            old_bounds_wkt = ""
            if "old" in widget_state:
                if len(widget_state["old"]) > 0:
                    old_bounds_wkt = maplibre_bounds_to_wkt(widget_state["old"]["bounds"])

            if new_bounds_wkt != old_bounds_wkt:
                handle_bounds_update(self, new_bounds_wkt, widget_state['new']['zoom'])

        if widget_state["type"] == "change" and widget_state["name"] == "clicked":
            new_click = np.array([widget_state["new"]["lng"], widget_state["new"]["lat"]])

            old_click = np.array([181, 91])
            if "old" in widget_state:
                if len(widget_state["old"]) > 0:
                    old_click = np.array([widget_state["old"]["lng"], widget_state["old"]["lat"]])

            # if not np.isclose(new_click, old_click, atol=0.000000001).all():
            #     handle_click_update(self, new_click[0], new_click[1])

    def check_for_update(self, drawn_items):
        # drawn_items = self.widget.get_state()["draw_feature_collection_all"]
        prev_drawn_items = self.get_prev_drawn_items()
        if str(drawn_items) != str(prev_drawn_items):
            self.set_prev_drawn_items(drawn_items)
            # the drawn content on the map was updated. This means different selectables might have
            # been selected, so we should update the filterables based on the new selections.
            return True
        return False

    def update_selections(self, marimo_widget) -> tuple[dict, dict]:
        drawn_items = marimo_widget.get_state()["draw_feature_collection_all"]
        needs_update = self.check_for_update(drawn_items)
        # print(drawn_items)
        if needs_update:
            print("drawn items updated")

        return self.current_selections, self.current_filtered_data
