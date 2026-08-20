import numpy as np
import polars as pl
from duckdb import DuckDBPyConnection, DuckDBPyRelation
from maplibre.ipywidget import MapWidget as MaplibreMap
from maplibre import MapOptions
from maplibre.basemaps import Carto
from maplibre.controls import FullscreenControl
from typing import Literal, Callable
from copy import deepcopy
from map.layers import LAYERS
from map.sources import Source, DynamicDataFrameSource, DuckDBSource, ParquetSource
from map.layers.layer import Layer
from map.filters import Filter, FILTER_TYPES_DICT
from map.helpers import (
    spatial_duckdb_connect,
    buffer_wkt_polygon,
    maplibre_bounds_to_wkt,
    geojson_polygon_to_wkt,
    GLOBAL_MAP_BOUNDS_WKT,
)
from logs import LOGGER

MaplibreMap._use_message_queue = False  # VERY IMPORTANT BUGFIX


class Map:
    """
    A map: holds data sources, layers and filters, runs the DuckDB spatial queries,
    and builds a maplibre widget.

    Framework-neutral - it depends only on anywidget/traitlets, so it renders anywhere
    anywidget does (Jupyter, VS Code, Colab...). Framework-specific wrappers in
    map_package/ui subclass it (e.g. marimo, which adds reactive selection values).
    """

    # maplibre widget traits we react to; observed in show()
    OBSERVED_TRAITS = [
        "view_state",
        "clicked",
        "draw_features_created",
        "draw_features_updated",
        "draw_features_deleted",
        "draw_features_selected",
    ]

    def __init__(self, theme: Literal["dark", "light"] = "dark"):

        self.theme = theme

        # source information
        self.sources: dict[str, Source] = {}
        self.bound_selectable_sources = []
        self.polygon_selectable_sources = []
        self.source_polars_schemas: dict[str, dict] = {}

        # layers/filters changed by the UI
        self.layers: dict[str, dict[str, Layer]] = {}  
        self.filters: dict[str, Filter] = {}

        # dataframes per source are kept up to date in these dictionaries
        self.data_in_bounds = {}
        self.data_in_drawn_polygons = {}

        # keeping track of map bounds / drawn selections and whether they have updated
        # -> see self.bounds_have_updated() and self.polygons_have_updated()
        self.bounds_wkt = ""
        self.old_bounds_wkt = ""
        self.current_zoom = None
        self.prev_zoom = None
        self.new_click = None
        self.old_click = None
        self.drawn_polygons = {}
        self.old_drawn_polygons = {}
        self.selected_polygon_ids = set()
        self.old_selected_polygon_ids = set()
        self.not_selected_polygon_ids = set()
        self.bound_updated_needed = False  # <- use these 2 if a filter updates, then need to re-update selections
        self.polygon_selection_update_needed = False

        self.duckdb_con: DuckDBPyConnection = spatial_duckdb_connect()
        self.widget = None

        # run after each interaction; lets non-reactive frontends (e.g. Jupyter) refresh
        # their own outputs. marimo doesn't need these - its cells re-run reactively.
        self._update_callbacks: list[Callable[["Map"], None]] = []

    def add_data(
            self, 
            name: str,
            df: pl.DataFrame,
            selected_by: Literal['bounds', 'polygon'] | list[Literal['bounds', 'polygon']] = None,
            storage: Literal['duckdb', 'parquet'] = 'duckdb',
            ram_bounded: bool = False
    ):
        """
        Add a dataframe as a data source that can be queried and rendered on the map.

        :param name: A name for the data so that layers/filters etc to refer to it
        :type name: str
        :param df: The input data, a polars dataframe
        :type df: pl.DataFrame
        :param selected_by: Whether to query the dataset from the map using the bounds or drawn polygon selection.
        :type selected_by: Literal['bounds', 'polygon'] | list[Literal['bounds', 'polygon']]
        :param storage: 'duckdb' keeps the simplified data as in-memory tables (fastest,
            more RAM); 'parquet' spills it to spatially-sorted parquet and streams from
            there (low RAM, data outside the viewport never loaded).
        :type storage: Literal['duckdb', 'parquet']
        :param ram_bounded: EXPERIMENTAL (parquet storage only, may be removed): build the
            simplified tables in a throwaway on-disk DuckDB with a memory cap so peak RAM
            during generation stays bounded, instead of in the map's in-memory connection.
        :type ram_bounded: bool
        """

        if storage == 'parquet':
            self.sources[name] = ParquetSource(name, self.duckdb_con, df, ram_bounded=ram_bounded)
        else:
            self.sources[name] = DuckDBSource(name, self.duckdb_con, df)

        self.source_polars_schemas[name] = df.schema

        if selected_by is not None: 

            if isinstance(selected_by, str):
                if selected_by == 'polygon': 
                    selected_by = ['polygon']
                elif selected_by == 'bounds':
                    selected_by = ['bounds']
                else: 
                    raise ValueError(f"Provided selected_by: '{selected_by}' is not valid.")

            if 'polygon' in selected_by:
                self.polygon_selectable_sources.append(name)
                self.data_in_drawn_polygons[name] = {}
            if 'bounds' in selected_by:
                self.bound_selectable_sources.append(name)
                self.data_in_bounds[name] = df.head(0)  # TODO: test this <-
            if ('bounds' not in selected_by) and ('polygon' not in selected_by): 
                raise ValueError(f"Provided selected_by: '{selected_by}' is not valid.")

        if name not in self.layers:
            self.layers[name] = {}

        if name not in self.filters:
            self.filters[name] = {}

    def add_dynamic_data(self, name: str):
        """
        Create a 'dynamic' data source, who's data can be repeatedly updated via set_data(name, data).
        If plotting a large dataset, you should create a static data source instead with add_data()
        
        :param name: name of the dynamic data source
        :type name: str
        """
        self.sources[name] = DynamicDataFrameSource(name)
        self.source_polars_schemas[name] = {}
        if name not in self.layers:
            self.layers[name] = {}
        if name not in self.filters:
            self.filters[name] = {}

    def set_data(self, name: str, df: pl.DataFrame):
        """
        Set the data for a dynamic data source
        
        :param name: name of dynamic data source
        :type name: str
        :param df: The data to set the source to
        :type df: pl.DataFrame
        """

        if name not in self.sources:
            raise ValueError(f"{name} not in self.sources...")
        if not isinstance(self.sources[name], DynamicDataFrameSource):
            raise ValueError(f"{name} is not a dynamic source. You can't set its data.")
        
        source: DynamicDataFrameSource = self.sources[name]
        source.set_data(df)
        self.source_polars_schemas[name] = df.schema

        for layer_name, layer in self.layers[name].items():

            if layer.use_centroid:
                self.m.set_data(layer_name, source.data_centroid_geojson)
            else: 
                self.m.set_data(layer_name, source.data_geojson)

            for property in layer.properties:
                self._update_layer_property(name, layer_name, property)

    def update_layer_data(self, name, data: DuckDBPyRelation): 
        if name not in self.sources:
            raise ValueError(f"{name} not in self.sources...")
        if not isinstance(self.sources[name], DuckDBSource):
            raise ValueError(f"{name} is not a dynamic source. You can't set its data.")
        
        self.sources[name].set_geojson_data(data)
        source: DuckDBSource = self.sources[name]
        self.source_polars_schemas[name] = data.pl().schema  # TODO: I hate this, fix
        
        for layer_name, layer in self.layers[name].items():
            if layer.use_centroid:
                self.m.set_data(layer_name, source.data_centroid_geojson)
            else: 
                self.m.set_data(layer_name, source.data_geojson)

            for property in layer.properties:
                self._update_layer_property(name, layer_name, property)

    def _handle_view_update(self, new_zoom: float, new_bounds_wkt: str):
        self.bounds_wkt = new_bounds_wkt
        self.current_zoom = new_zoom

        if self.bounds_wkt != self.old_bounds_wkt: 
            for source_name in self.sources: 
                if isinstance(self.sources[source_name], DuckDBSource):
                    
                    LOGGER.debug("zoom %s -> %s", self.prev_zoom, self.current_zoom)
                    if self.current_zoom > self.sources[source_name].min_zoom_simplified:
                        data = self.sources[source_name].get_data(
                            self.current_zoom, 
                            self.bounds_wkt, 
                            self._build_source_filter_sql(source_name)
                        )
                        self.update_layer_data(source_name, data)
                        self.data_in_bounds[source_name] = data
                    else:
                        if (self.current_zoom <= self.sources[source_name].min_zoom_simplified) and (self.prev_zoom is not None) and (self.prev_zoom > self.sources[source_name].min_zoom_simplified):
                            data = self.sources[source_name].get_data(
                                self.current_zoom, 
                                GLOBAL_MAP_BOUNDS_WKT, 
                                self._build_source_filter_sql(source_name)
                            )
                            self.update_layer_data(source_name, data)

                        data = self.sources[source_name].get_data(
                            self.current_zoom, 
                            self.bounds_wkt, 
                            self._build_source_filter_sql(source_name)
                        )
                        self.data_in_bounds[source_name] = data
                        

        
        # TODO: and have a bound selectable source
        # if self.bounds_wkt != self.old_bounds_wkt:
        #     self._update_selection_data()
        #     for polygon_id in self.drawn_polygons:
        #         self._update_selection_data(polygon_id=polygon_id)

        self.old_bounds_wkt = self.bounds_wkt
        self.prev_zoom = self.current_zoom


    def add_layer(self, source_name: str, layer_type: str, layer_name: str = None):
        """
        Add a layer for a given data source on the map. Possible values for layer_type: 
        - 'fill'
        - 'fill extrusion'
        - 'line'
        - 'circle'
        - 'heatmap'
        - 'text'
        
        :param source_name: The source to use for the layer
        :type source_name: str
        :param layer_type: Which layer type to use
        :type layer_type: str
        :param layer_name: identifier for the layer ('_n' suffix will be added if not unique)
        :type layer_name: str
        """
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

    def add_filter(self, source_name: str, col: str, filter_name: str = None, filter_type: str = None):
        """
        Add a filter to one of the static data sources. All layers using this source should be affected
        by this filter.
        
        :param source_name: The source which the filter filters. Cannot be a dynamic data source
        :type source_name: str
        :param col: Which column of the source is used for filtering
        :type col: str
        :param filter_name: An itentifier for the filter ('_n' suffix will be added if not unique)
        :type filter_name: str
        :param filter_type: What sort of filter. E.g. 'range'
        :type filter_type: str
        """

        if filter_type is None: 
            if 'default_filter_type' in self.sources[source_name].columns[col]:
                filter_type = self.sources[source_name].columns[col]['default_filter_type']
            else: 
                raise ValueError(f"No filter type provided, and no default_filter_type inferred for {source_name}")

        if isinstance(self.sources[source_name], DynamicDataFrameSource): 
            raise ValueError("Tried to add a filter to a dynamic data source. This isn't supported")
        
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

    def _create_maplibre_map(self):
        """
        Create the Maplibre map widget, and add the sources/layers according to our defined Source 
        and Layer objects that we added to self.sources and self.layers
        """

        self.m: MaplibreMap = MaplibreMap(
            MapOptions(
                style=Carto.DARK_MATTER_NOLABELS if self.theme == "dark" else Carto.VOYAGER_NOLABELS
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
            # DuckDB-backed sources (incl. ParquetSource) register their own source;
            # dynamic sources are wired through their layers instead.
            if isinstance(source, DuckDBSource):
                self.m.add_source(source.name, source.maplibre_source)
                self.m.add_source(source.centroid_name, source.maplibre_centroid_source)
            for layer in self.layers[source_name].values():
                self.m.add_layer(
                    layer.to_maplibre()
                )
        
        # NOTE: Potential bug in py-maplibre, never gets set to True even after rendering
        # So explicitly set to True here for now, seems to solve problems...
        self.m._rendered = True  

    def _update_layer_property(self, source_name, layer_name, property, value=None, by=None):
        """
        Update the properties of a layer, also updating the maplibre map itself 
        via 'set_paint_property' or 'set_layout_property' to actually change colors etc 

        :param self: Description
        :param source_name: Description
        :param layer_name: Description
        :param property: Description
        :param value: Description
        :param by: Description
        """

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

    def _update_filter_property(self, source_name: str, filter_name: str, filter_properties: dict):
        """
        This function gets called by UI components to actually update the map when a filter property is 
        updated. Updates our Filter objects, and reconverts and updates the Maplibre filter properties.
        
        :param source_name: An existing source name
        :type source_name: str
        :param filter_name: An existing filter name
        :type filter_name: str
        :param filter_properties: Dictionary of filter properties recieved from the UI component
        :type filter_properties: dict
        """
        self.filters[source_name][filter_name].update_properties(filter_properties)

        maplibre_filters = ['all'] 
        for filter_name in self.filters[source_name]:
            maplibre_filters.append(
                self.filters[source_name][filter_name].to_maplibre_property()
            )

        for layer_name in self.layers[source_name]:
            self.m.set_filter(layer_name, maplibre_filters)

        self._update_selection_data(source_name=source_name)
        for polygon_id in self.drawn_polygons:
            self._update_selection_data(source_name=source_name, polygon_id=polygon_id)

        self.bound_updated_needed = True 
        self.polygon_selection_update_needed = True

    def _build_source_filter_sql(self, source_name: str):
        """
        Combine all filter sql conditions for one source with 'AND'
        """
        sql_filter_string = ""
        for filter in self.filters[source_name].values():
            sql_filter_string += f"AND {filter.to_sql_condition()}\n"
        return sql_filter_string
        
    def show(self) -> MaplibreMap:
        """
        Build the maplibre widget, wire up interactivity, and return it. The result is
        a plain anywidget, so it displays directly in Jupyter/VS Code/Colab.
        """
        self._create_maplibre_map()
        self.m.observe(self.handle_update, names=self.OBSERVED_TRAITS)
        return self.m

    def on_update(self, callback: Callable[["Map"], None]) -> "Map":
        """
        Register a function to run after each map interaction (pan, click, polygon
        draw/select). Useful in non-reactive frontends like Jupyter to refresh an
        output when the selection changes. Returns self so calls can be chained.
        """
        self._update_callbacks.append(callback)
        return self

    def handle_update(self, change: dict):
        """
        Apply a maplibre widget trait change to the map's state. Wired to the widget in
        show(); frontends may also call it from their own observers.
        """
        name = change.get("name")

        if change["type"] == "change" and name == "view_state":
            bounds_wkt = maplibre_bounds_to_wkt(change["new"]["bounds"])
            self._handle_view_update(change["new"]["zoom"], bounds_wkt)

        if change["type"] == "change" and name == "clicked":
            self.new_click = np.array([change["new"]["lng"], change["new"]["lat"]])
            self.old_click = np.array([181, 91])
            if "old" in change and len(change["old"]) > 0:
                self.old_click = np.array([change["old"]["lng"], change["old"]["lat"]])

        if change["type"] == "change" and name == "draw_features_created":
            for created in change["new"]:
                if created["id"] not in self.drawn_polygons:
                    self.drawn_polygons[created["id"]] = geojson_polygon_to_wkt(created["geometry"])
                    self._update_selection_data(polygon_id=created["id"])

        if change["type"] == "change" and name == "draw_features_updated":
            for updated in change["new"]:
                self.drawn_polygons[updated["id"]] = geojson_polygon_to_wkt(updated["geometry"])
                self._update_selection_data(polygon_id=updated["id"])

        if change["type"] == "change" and name == "draw_features_deleted":
            for deleted in change["new"]:
                if deleted["id"] in self.drawn_polygons:
                    self._delete_polygon_selection_data(deleted["id"])

        # a 'created' event can also change the selection without a separate
        # 'selected' event, so this branch handles 'created' too
        if change["type"] == "change" and name in ("draw_features_selected", "draw_features_created"):
            self.selected_polygon_ids = set()
            self.not_selected_polygon_ids = set()
            for selected in change["new"]:
                self.selected_polygon_ids.add(selected["id"])
                if selected["id"] not in self.drawn_polygons:
                    self.drawn_polygons[selected["id"]] = geojson_polygon_to_wkt(selected["geometry"])
                    self._update_selection_data(polygon_id=selected["id"])
            for polygon_id in self.drawn_polygons:
                if polygon_id not in self.selected_polygon_ids:
                    self.not_selected_polygon_ids.add(polygon_id)

        for callback in self._update_callbacks:
            callback(self)

    def to_bundle(self, path: str) -> str:
        """
        Serialize this map's processed data + configured sources/layers/filters to a
        self-contained IR bundle directory (parquet + manifest.json). Both the native
        Python widget and a future JS/duckdb-wasm widget consume the same bundle.

        :param path: Output directory for the bundle.
        :type path: str
        :return: The bundle path.
        :rtype: str
        """
        from map.bundle import write_bundle
        return write_bundle(self, path)

    def _update_selection_data(self, source_name: str = None, polygon_id: str = None):
        """
        Should be called by anything that could change what data on the map currently intersects the
        visible bounds and/or the drawn polygons. I.e. filter changes might filter the contents of 
        the selections, and we'd want that reflected when we fetch selection data. Likewise anytime the
        polygons or the map itself moves, this gets called. 
        
        When polygon_id = None is provided, bound selections are updated. Otherwise update selections for 
        specific polygons.

        This is only gets called internally - it just queries the data when the update happens and updates 
        dictionaries storing the most up-to-date selections. The 'get_data...' functions are just accessing 
        these dictionary entries. 

        NOTE: polygon-selected data is also bound-selected. 
        TODO: try polygon select outside of visible bounds
        
        :param source_name: Description
        :type source_name: str
        :param polygon_id: Description
        :type polygon_id: str
        """
        if polygon_id is None:
            sources_to_update = self.bound_selectable_sources
            if source_name is not None:
                if source_name not in self.bound_selectable_sources: 
                    return 
                sources_to_update = [source_name]
            
            intersection_geometry = f"ST_GeomFromText('{self.bounds_wkt}')"
        else:
            sources_to_update: list[str] = self.polygon_selectable_sources
            if source_name is not None: 
                if source_name not in self.polygon_selectable_sources:
                    return 
                sources_to_update = [source_name]

            intersection_geometry = f"ST_Intersection(ST_GeomFromText('{self.drawn_polygons[polygon_id]}'), ST_GeomFromText('{self.bounds_wkt}'))"

        for source in sources_to_update:
            if isinstance(self.sources[source], DuckDBSource):
                table_to_fetch = self.sources[source].table_to_fetch(self.current_zoom)
            else:
                raise ValueError(f"Selection not supported for source type: {type(self.sources[source]).__name__}")

            sql_filter_string = ""
            for filter in self.filters[source].values():
                sql_filter_string += f"AND {filter.to_sql_condition()}\n"
            
            # TODO: refactor: multiple source types.
            result = self.duckdb_con.sql(f"""
                SELECT
                    * EXCLUDE (geom, centroid),
                    ST_AsText(ST_Intersection(geom, {intersection_geometry})) AS geom,
                    ST_AsText(ST_Centroid(ST_Intersection(geom, {intersection_geometry}))) AS centroid
                FROM {table_to_fetch}
                WHERE ST_Intersects(geom, {intersection_geometry})
                {sql_filter_string}
            """).pl()

            # with db_connect_func() as con:
            #     result = con.sql(f"""
            #         SELECT 
            #             * EXCLUDE (geom, centroid), 
            #             ST_AsText(ST_Intersection(geom, {intersection_geometry})) AS geom,
            #             ST_AsText(ST_Intersection(geom, {intersection_geometry})) AS centroid
            #         FROM {table_to_fetch} 
            #         WHERE ST_Intersects(geom, {intersection_geometry})
            #         {sql_filter_string}""").pl()
            #     
            if polygon_id is None:
                self.data_in_bounds[source] = result
            else: 
                self.data_in_drawn_polygons[source][polygon_id] = result

    def _delete_polygon_selection_data(self, polygon_id: str):
        """
        Delete a drawn polygon from the drawn_polygons dictionary, clear or selection data, and 
        remove from the 'selected' or 'not selected' lists
        """
        self.drawn_polygons.pop(polygon_id, None)
        self.selected_polygon_ids.discard(polygon_id)
        self.not_selected_polygon_ids.discard(polygon_id)

        for s in self.polygon_selectable_sources:
            self.data_in_drawn_polygons[s].pop(polygon_id, None)

    # -----------------------------------------------------
    # Functions for checking if bounds or drawn polygons have updated

    def bounds_have_updated(self):
        """
        A one time check, which returns true only if the map bounds have been updated 
        since this last time this function was called. If returns true, perhaps this 
        could be used to trigger a set_data() call, updating a DynamicLayer?
        """
        have_updated = (self.bounds_wkt != self.old_bounds_wkt) or self.bound_updated_needed
        self.old_bounds_wkt = self.bounds_wkt
        self.bound_updated_needed = False
        return have_updated
    
    def polygons_have_updated(self):
        """
        A one time check, which returns true only if the drawn polygons have been updated 
        since this last time this function was called. If returns true, perhaps this 
        could be used to trigger a set_data() call, updating a DynamicLayer?
        """
        have_updated = self.drawn_polygons != self.old_drawn_polygons
        have_updated = have_updated or (self.selected_polygon_ids != self.old_selected_polygon_ids)
        have_updated = have_updated or self.polygon_selection_update_needed
        self.old_drawn_polygons = deepcopy(self.drawn_polygons)
        self.old_selected_polygon_ids = deepcopy(self.selected_polygon_ids)
        self.polygon_selection_update_needed = False
        return have_updated
    
    # ---------------------------------------------------------------
    # Functions for selecting data from the mapo
        
    def get_data_in_polygon(self, source_name: str, polygon_id: str) -> pl.DataFrame:
        """
        Return the data that intersects a specific drawn polygon on the map. Only returns data for 
        sources created by add_data() with 'polygons' in the 'selected_by' argument. Returns 
        a polars dataframe.
        
        :param source_name: Which data source (optional)
        :type source_name: str
        :param polygon_id: The id of the drawn polygon (see self.drawn_polygons).
        :type polygon_id: str
        :return:
        :rtype: DataFrame | dict[str, DataFrame]
        """
        if source_name not in self.polygon_selectable_sources:
            raise ValueError(f'{source_name} was not set as a polygon-selectable source.')
        if polygon_id not in self.data_in_drawn_polygons[source_name]:
            raise ValueError(f'Missing data for the polygon id: {polygon_id}')
        return self.data_in_drawn_polygons[source_name][polygon_id]
    
    def get_data_in_polygons(self, source_name: str = None, polygon_ids: list[str] | set[str] = None) -> pl.DataFrame | dict[str, pl.DataFrame]:
        """
        Return the data that intersects ANY drawn polygons on the map. Only returns data for 
        sources created by add_data() with 'polygons' in the 'selected_by' argument. Returns 
        a polars dataframe (or dictionary of dataframes if source_name not specified)
        
        :param source_name: Which data source (optional)
        :type source_name: str
        :param polygon_ids: Optional subset of polygons to consider, if you know the polygon ids (see self.drawn_polygons).
        :type polygon_ids: list[str] | set[str]
        :return:
        :rtype: DataFrame | dict[str, DataFrame]
        """

        if len(self.polygon_selectable_sources) == 0: 
            raise ValueError(f"To use this function, you need to create at least 1 source via self.add_data(..., select_by='polygon')")

        if polygon_ids is None:
            polygon_ids = list(self.drawn_polygons.keys())

        if len(polygon_ids) == 0: 
            if source_name is not None: 
                return pl.DataFrame(schema=self.source_polars_schemas[source_name])
            else: 
                return {s: pl.DataFrame(schema=self.source_polars_schemas[s]) for s in self.polygon_selectable_sources}
        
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

    def get_data_in_selected_polygons(self, source_name: str = None) -> pl.DataFrame | dict[str, pl.DataFrame]:
        """
        Return the data that intersects the SELECTED drawn polygons on the map. Only returns 
        data for sources created by add_data() with 'polygons' in the 'selected_by' argument. 
        Returns a polars dataframe (or dictionary of dataframes if source_name not specified)
        
        :param source_name: Which data source (optional)
        :type source_name: str
        :return:
        :rtype: DataFrame | dict[str, DataFrame]
        """
        return self.get_data_in_polygons(source_name, polygon_ids=self.selected_polygon_ids)
    
    def get_data_in_not_selected_polygons(self, source_name: str = None) -> pl.DataFrame | dict[str, pl.DataFrame]:
        """
        Return the data that intersects the NOT-SELECTED drawn polygons on the map. Only returns 
        data for sources created by add_data() with 'polygons' in the 'selected_by' argument. 
        Returns a polars dataframe (or dictionary of dataframes if source_name not specified)
        
        :param source_name: Which data source (optional)
        :type source_name: str
        :return:
        :rtype: DataFrame | dict[str, DataFrame]
        """
        return self.get_data_in_polygons(source_name, polygon_ids=self.not_selected_polygon_ids)

    def get_data_in_bounds(self, source_name: str = None) -> pl.DataFrame | dict[str, pl.DataFrame]:
        """
        Return the data that is visible in the map - i.e. query the data who's geometries interesect 
        the current map bounds. Only returns data for sources created by add_data() with 'polygons' 
        in the 'selected_by' argument. Returns a polars dataframe (or dictionary of dataframes if 
        source_name not specified)

        :param source_name: Which data source (optional)
        :type source_name: str
        :return:
        :rtype: DataFrame | dict[str, DataFrame]
        """

        if source_name not in self.bound_selectable_sources:
            raise ValueError(f'{source_name} was not set as a bound-selectable source.')
        
        if source_name is not None and source_name in self.data_in_bounds: 
            return self.data_in_bounds[source_name]
        else:
            return self.data_in_bounds

    def get_data_in_bounds_polars(self, source_name: str) -> pl.DataFrame :
        """
        Return the data that is visible in the map - i.e. query the data who's geometries interesect 
        the current map bounds. Only returns data for sources created by add_data() with 'polygons' 
        in the 'selected_by' argument. Returns a polars dataframe (or dictionary of dataframes if 
        source_name not specified)

        :param source_name: Which data source (optional)
        :type source_name: str
        :return:
        :rtype: DataFrame | dict[str, DataFrame]
        """

        if source_name not in self.bound_selectable_sources:
            raise ValueError(f'{source_name} was not set as a bound-selectable source.')

        # data_in_bounds may hold a duckdb relation (from a view update) or a polars
        # frame (from a selection update); normalise to polars either way.
        data = self.data_in_bounds[source_name]
        return data if isinstance(data, pl.DataFrame) else data.pl()
