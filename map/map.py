import marimo as mo
import polars as pl
from maplibre import Layer, MapOptions
from maplibre.basemaps import Carto, MAPLIBRE_DEMO_TILES
from maplibre.controls import FullscreenControl
from maplibre.ipywidget import MapWidget as MaplibreMap

from duckdb_tile_server.duckdb_tile_server import DuckDBTileServer
from map.config import FILTER_TYPES_DICT  # LAYER_TYPES_DICT
from map.layers import LAYERS
from map.sources.source import Source
from map.sources.static_source import StaticSource
from map.sources.dynamic_source import DynamicSource
from map.layers.layer import Layer
from map.filters.filter import Filter

MaplibreMap._use_message_queue = False  # VERY IMPORTANT BUGFIX


class Map:
    """
    A map widget
    """

    def __init__(self):

        self.widget = None
        self.sources: dict[str, Source] = {}  # STATIC, generated when data uploaded
        self.layers: dict[str, dict[str, Layer]] = {}  # DYNAMIC, changed by the UI
        self.filters: dict[str, Filter] = {}

        self.selectable_sources = []
        self.data_in_bounds = {}
        # self.get_legend, self.set_legend = mo.state({})

        # self.get_prev_drawn_items, self.set_prev_drawn_items = mo.state({})

        self.tile_server: DuckDBTileServer = DuckDBTileServer()

    def add_data(self, name: str, df: pl.DataFrame, selectable: bool = False):

        self.tile_server.add_data(name, df)

        self.sources[name] = StaticSource(self.tile_server, name)
        self.selectable_sources.append(name)

        if name not in self.layers:
            self.layers[name] = {}

        if name not in self.filters:
            self.filters[name] = {}

    def add_dynamic_data(self, name:str):
        self.sources[name] = DynamicSource(self.tile_server, name)

    def set_data(self, name:str, df: pl.DataFrame):

        if name not in self.sources:
            raise ValueError(f"{name} not in self.sources...")
        if not isinstance(self.sources[name], DynamicSource):
            raise ValueError(f"{name} is not a dynamic source. You can't set it's data.")
        
        self.sources[name].set_data(df)

    def add_layer(self, source_name, layer_type, layer_name=None):

            
        if layer_name is None or layer_name == "":
            layer_name = f"{source_name}_{layer_type}_layer"

        # if the name already exists, add _N suffix
        i = 2
        name_unadjusted = layer_name
        while layer_name in self.layers[source_name]:
            layer_name = f"{name_unadjusted}_{i}"
            i += 1

        layer = LAYERS[layer_type](self.sources[source_name], layer_name)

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
        i = 2
        name_unadjusted = filter_name
        while filter_name in self.filters[source_name]:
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
        """ 
        Update the properties of a layer, also updating the maplibre map itself 
        via 'set_paint_property' or 'set_layout_property' to actually change colors etc 
        """

        # self.m._use_message_queue = True

        layer = self.layers[source_name][layer_name]
        layer.update_property(property, value, by)

        if 'is_layout_property' in layer.properties[property] and layer.properties[property]['is_layout_property']:
            print('updating a layout property!')
            self.m.set_layout_property(
                layer_name, 
                layer.to_maplibre_property_name(property), 
                layer.properties[property]['to_maplibre_property'](value, by)
            )
        else:
            self.m.set_paint_property(
                layer_name, 
                layer.to_maplibre_property_name(property), 
                layer.properties[property]['to_maplibre_property'](value, by)
            )

    def update_filter_property(self, source_name, filter_name, filter_properties: dict):
        self.filters[source_name][filter_name].update_properties(filter_properties)

        maplibre_filters = ['all'] 
        for filter_name in self.filters[source_name]:
            maplibre_filters.append(
                self.filters[source_name][filter_name].to_maplibre_property()
            )

        for layer_name in self.layers[source_name]:
            # TODO: handle multiple filters per source here too
            self.m.set_filter(
                layer_name, 
                maplibre_filters
                # self.filters[source_name][filter_name].to_maplibre_property()
            )

        self.update_data_in_bounds(source_name=source_name)
        

    def show(self):
        self.create_maplibre_map()
        return self.m

    def update_data_in_bounds(self, new_bounds_wkt: str = None, zoom: int = None, source_name: str = None):
        # self.data_in_bounds = {}


        sources_to_update = self.selectable_sources
        if source_name is not None:
            if source_name not in self.selectable_sources: 
                return 
            sources_to_update = [source_name]

        if new_bounds_wkt is not None:
            self.current_bounds = new_bounds_wkt
        if zoom is not None: 
            self.current_zoom = zoom

        for source in sources_to_update:
            table_to_fetch = self.tile_server.table_to_fetch(source, self.current_zoom)

            sql_filter_string = ""
            for filter in self.filters[source].values():
                sql_filter_string += f"AND {filter.to_sql_condition()}\n"

            with self.tile_server.connect() as con:
                result = con.sql(f"""
                    SELECT 
                        * EXCLUDE (geom, centroid), 
                        ST_AsText(ST_Intersection(geom, ST_GeomFromText('{self.current_bounds}'))) AS geom,
                        ST_AsText(ST_Intersection(geom, ST_GeomFromText('{self.current_bounds}'))) AS centroid
                    FROM {table_to_fetch} 
                    WHERE ST_Intersects(geom, ST_GeomFromText('{self.current_bounds}'))
                    {sql_filter_string}""").pl()
                self.data_in_bounds[source] = result


    def get_data_in_bounds(self, source_name: str = None):
        if source_name is not None and source_name in self.data_in_bounds: 
            return self.data_in_bounds[source_name]
        else:
            return self.data_in_bounds

