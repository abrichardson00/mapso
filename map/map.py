import marimo as mo
import polars as pl
from maplibre.ipywidget import MapWidget as MaplibreMap
from maplibre import MapOptions
from maplibre.basemaps import Carto
from maplibre.controls import FullscreenControl
from typing import Literal
from copy import deepcopy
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

        self.source_polars_schemas: dict[str, dict] = {}
        # self.selectable_sources = {'polygon' : [], 'bounds' : []}
        # self.data_in_selection = {'polygon' : {}, 'bounds' : {}}
        self.bound_selectable_sources = []
        self.data_in_bounds = {}
        self.polygon_selectable_sources = []
        self.data_in_drawn_polygons = {}
        
        # self.get_legend, self.set_legend = mo.state({})

        self.prev_filter_string = ""
        self.prev_bounds_string = ""
        self.prev_selection_string = ""

        self.bounds_wkt = ""
        self.old_bounds_wkt = ""
        self.new_click = None
        self.old_click = None

        self.drawn_polygons = {}
        self.old_drawn_polygons = {}
        self.selected_polygon_ids = set()
        self.old_selected_polygon_ids = set()

        self.not_selected_polygon_ids = set()

        # self.get_prev_drawn_items, self.set_prev_drawn_items = mo.state({})

        self.tile_server: DuckDBTileServer = DuckDBTileServer()

    def add_data(self, name: str, df: pl.DataFrame, selected_by: Literal[None, 'bounds', 'polygon'] = None):

        self.tile_server.add_data(name, df)
        self.sources[name] = StaticSource(self.tile_server, name)
        self.source_polars_schemas[name] = df.schema

        if selected_by is not None: 
            if selected_by == 'polygon':
                self.polygon_selectable_sources.append(name)
                self.data_in_drawn_polygons[name] = {}
            elif selected_by == 'bounds':
                self.bound_selectable_sources.append(name)
                self.data_in_bounds[name] = df.head(0) # TODO: test this <-
            else: 
                raise ValueError(f"Provided selected_by: '{selected_by}' is not valid.")

        if name not in self.layers:
            self.layers[name] = {}

        if name not in self.filters:
            self.filters[name] = {}

    def add_dynamic_data(self, name: str):
        self.sources[name] = DynamicSource(name)
        self.source_polars_schemas[name] = {}
        if name not in self.layers:
            self.layers[name] = {}
        if name not in self.filters:
            self.filters[name] = {}

    def set_data(self, name: str, df: pl.DataFrame):
        """
        Set the data for a dynamic data source
        
        :param self: Description
        :param name: Description
        :type name: str
        :param df: Description
        :type df: pl.DataFrame
        """

        if name not in self.sources:
            raise ValueError(f"{name} not in self.sources...")
        if not isinstance(self.sources[name], DynamicSource):
            raise ValueError(f"{name} is not a dynamic source. You can't set its data.")
        
        source: DynamicSource = self.sources[name]
        source.set_data(df)
        self.source_polars_schemas[name] = df.schema

        for layer_name, layer in self.layers[name].items():

            if layer.use_centroid:
                self.m.set_data(layer_name, source.data_centroid_geojson)
            else: 
                self.m.set_data(layer_name, source.data_geojson)

            for property in layer.properties:
                self.update_layer_property(name, layer_name, property)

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
        """
        Create the Maplibre map widget, and add the sources/layers according to our defined Source 
        and Layer objects that we added to self.sources and self.layers
        """

        self.m: MaplibreMap = MaplibreMap(
            MapOptions(
                style=Carto.DARK_MATTER_NOLABELS if mo.app_meta().theme == 'dark' else Carto.VOYAGER_NOLABELS  # TODO: move theme setting to marimo specific file
            ), 
            height=500
        )

        # NOTE: Potential bug in py-maplibre, messages like set-projection sometimes dont get set
        # when we create the map object, unless we set this to False:
        self.m._use_message_queue = False

        self.m.set_projection(type="vertical-perspective")
        self.m.add_control(FullscreenControl())
        self.m.add_mapbox_draw()

        for source_name, source in self.sources.items():
            if isinstance(source, StaticSource):
                self.m.add_source(source.name, source.maplibre_source)
                self.m.add_source(source.centroid_name, source.maplibre_centroid_source)
            for layer in self.layers[source_name].values():
                self.m.add_layer(
                    layer.to_maplibre()
                )
        
        # NOTE: Potential bug in py-maplibre, never gets set to True even after rendering
        # So explicitly set to True here for now
        self.m._rendered = True  

    def update_layer_property(self, source_name, layer_name, property, value=None, by=None):
        """ 
        Update the properties of a layer, also updating the maplibre map itself 
        via 'set_paint_property' or 'set_layout_property' to actually change colors etc 
        """

        # self.m._use_message_queue = True

        layer = self.layers[source_name][layer_name]

        if value is None:
            value = layer.properties[property]['value']
        if by is None:
            by = layer.properties[property]['by']

        layer.update_property(property, value, by)

        if 'is_layout_property' in layer.properties[property] and layer.properties[property]['is_layout_property']:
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

        self.update_selection_data(source_name=source_name, bounds=False)
        self.update_selection_data(source_name=source_name, bounds=True)
        
    def show(self):
        self.create_maplibre_map()
        return self.m

    def update_selection_data(self, source_name: str = None, polygon_id: str = None):

        if polygon_id is None:
            sources_to_update = self.bound_selectable_sources
            if source_name is not None:
                if source_name not in self.bound_selectable_sources: 
                    return 
                sources_to_update = [source_name]
            
            intersection_geometry = f"ST_GeomFromText('{self.bounds_wkt}')"
        else:
            sources_to_update = self.polygon_selectable_sources
            if source_name is not None: 
                if source_name not in self.polygon_selectable_sources:
                    return 
                sources_to_update = [source_name]

            intersection_geometry = f"ST_Intersection(ST_GeomFromText('{self.drawn_polygons[polygon_id]}'), ST_GeomFromText('{self.bounds_wkt}'))"

        print(f'updating sources: {sources_to_update}')
        for source in sources_to_update:
            table_to_fetch = self.tile_server.table_to_fetch(source, self.current_zoom)

            sql_filter_string = ""
            for filter in self.filters[source].values():
                sql_filter_string += f"AND {filter.to_sql_condition()}\n"

            with self.tile_server.connect() as con:
                result = con.sql(f"""
                    SELECT 
                        * EXCLUDE (geom, centroid), 
                        ST_AsText(ST_Intersection(geom, {intersection_geometry})) AS geom,
                        ST_AsText(ST_Intersection(geom, {intersection_geometry})) AS centroid
                    FROM {table_to_fetch} 
                    WHERE ST_Intersects(geom, {intersection_geometry})
                    {sql_filter_string}""").pl()
                
            if polygon_id is None:
                self.data_in_bounds[source] = result
            else: 
                self.data_in_drawn_polygons[source][polygon_id] = result

    def delete_polygon_selection_data(self, polygon_id: str):
        print('deleting polygon data')
        for s in self.polygon_selectable_sources:
            self.data_in_drawn_polygons[s].pop(polygon_id)

    def bounds_have_updated(self):
        """
        A one time check, which returns true only if the map bounds have been updated 
        since this last time this function was called. If returns true, perhaps this 
        could be used to trigger a set_data() call, updating a DynamicLayer?
        """
        have_updated = self.bounds_wkt != self.old_bounds_wkt
        self.old_bounds_wkt = self.bounds_wkt
        return have_updated
    
    def polygons_have_updated(self):
        """
        A one time check, which returns true only if the drawn polygons have been updated 
        since this last time this function was called. If returns true, perhaps this 
        could be used to trigger a set_data() call, updating a DynamicLayer?
        """
        print(self.drawn_polygons)
        print(self.old_drawn_polygons)
        have_updated = self.drawn_polygons != self.old_drawn_polygons
        have_updated = have_updated or (self.selected_polygon_ids != self.old_selected_polygon_ids)
        self.old_drawn_polygons = deepcopy(self.drawn_polygons)
        self.old_selected_polygon_ids = deepcopy(self.selected_polygon_ids)
        return have_updated
        
    def get_data_in_polygon(self, source_name: str, polygon_id: str):
        if source_name not in self.polygon_selectable_sources:
            raise ValueError(f'{source_name} was not set as a polygon-selectable source.')
        if polygon_id not in self.data_in_drawn_polygons[source_name]:
            raise ValueError(f'Missing data for the polygon id: {polygon_id}')
        return self.data_in_drawn_polygons[source_name][polygon_id]
    
    def get_data_in_polygons(self, source_name: str = None, polygon_ids: set[str] = None) -> pl.DataFrame | dict[str, pl.DataFrame] | None:

        if len(self.polygon_selectable_sources) == 0: 
            raise ValueError(f"To use this function, you need to create at least 1 source via self.add_data(..., select_by='polygon')")

        if polygon_ids is None:
            polygon_ids = list(self.drawn_polygons.keys())
            print(polygon_ids)
            if len(polygon_ids) == 0: 
                if source_name is not None: 
                    return pl.DataFrame(schema=self.source_polars_schemas[source_name])
                else: 
                    return {s: pl.DataFrame(schema=self.source_polars_schemas[s]) for s in self.polygon_selectable_sources}
        
        print(polygon_ids)
        if source_name is not None: 
            df = pl.concat([self.get_data_in_polygon(source_name, polygon_id) for polygon_id in polygon_ids], how='vertical')
            self.source_polars_schemas[source_name] = df.schema
            return df
        else: 
            selections = {}
            for source_name in self.polygon_selectable_sources:
                selections[source_name] = pl.concat([self.get_data_in_polygon(source_name, polygon_id) for polygon_id in polygon_ids], how='vertical')
                self.source_polars_schemas[source_name] = selections[source_name].schema

            return selections

    def get_data_in_selected_polygons(self, source_name: str = None):
        return self.get_data_in_polygons(source_name, polygon_ids=self.selected_polygon_ids)
    
    def get_data_in_not_selected_polygons(self, source_name: str = None):
        return self.get_data_in_polygons(source_name, polygon_ids=self.not_selected_polygon_ids)
    
    # def get_data_in_all_polygons(self, source_name: str = None):
    #     return self.get_data_in_polygons(source_name)

    def get_data_in_bounds(self, source_name: str = None):

        if source_name not in self.bound_selectable_sources:
            raise ValueError(f'{source_name} was not set as a bound-selectable source.')
        
        if source_name is not None and source_name in self.data_in_bounds: 
            return self.data_in_bounds[source_name]
        else:
            return self.data_in_bounds
