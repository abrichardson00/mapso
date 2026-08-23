import numpy as np
import polars as pl
from duckdb import DuckDBPyConnection, DuckDBPyRelation
from maplibre.ipywidget import MapWidget as MaplibreMap
from maplibre import MapOptions
from maplibre.basemaps import Carto
from maplibre.controls import FullscreenControl
from typing import Literal, Callable
from copy import deepcopy
from map_package.map.layers import LAYERS
from map_package.map.sources import Source, DynamicDataFrameSource, DuckDBSource, ParquetSource, CubeSource, CubeParquetSource
from map_package.map.preprocess import looks_point_like
from map_package.map.layers.layer import Layer
from map_package.map.filters import Filter, FILTER_TYPES_DICT
from map_package.map.helpers import (
    spatial_duckdb_connect,
    buffer_wkt_polygon,
    maplibre_bounds_to_wkt,
    geojson_polygon_to_wkt,
    GLOBAL_MAP_BOUNDS_WKT,
)
from map_package.logs import LOGGER

MaplibreMap._use_message_queue = False  # VERY IMPORTANT BUGFIX

# a zoom high enough that table_to_fetch()/_parquet_for_zoom() always resolve to the
# full-resolution (base) table - used by full_resolution selection queries
_FULL_RES_ZOOM = 10 ** 9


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
            storage: Literal['auto', 'duckdb', 'parquet', 'cube', 'cube_parquet'] = 'auto',
            ram_bounded: bool = False,
            dimensions: list[str] = None,
            parse_dates: dict = None,
            simplification=None
    ):
        """
        Add a dataframe as a data source that can be queried and rendered on the map.

        :param name: A name for the data so that layers/filters etc to refer to it
        :type name: str
        :param df: The input data, a polars dataframe
        :type df: pl.DataFrame
        :param selected_by: Whether to query the dataset from the map using the bounds or drawn polygon selection.
        :type selected_by: Literal['bounds', 'polygon'] | list[Literal['bounds', 'polygon']]
        :param storage: 'auto' (default) picks a parquet-backed backend by geometry:
            'cube_parquet' for point data (aggregation + correct filtering of aggregated
            views), 'parquet' for lines/polygons (the cube renders aggregated levels as
            POINTS, which a fill/line layer can't draw - single-aggregate parquet keeps the
            geometry type and just simplifies it). Both stream from spatially-sorted parquet.
            Explicit options: 'duckdb' (in-memory tables, fastest, more RAM); 'parquet'
            (single-aggregate, streamed); 'cube' (in-memory cube - per-bin x dimension
            groups, exact aggregated-view filtering); 'cube_parquet' (cube, streamed).
        :type storage: Literal['auto', 'duckdb', 'parquet', 'cube', 'cube_parquet']
        :param dimensions: cube storage only - explicit list of dimension columns; if
            omitted they are auto-detected by cardinality.
        :type dimensions: list[str]
        :param ram_bounded: EXPERIMENTAL (parquet storage only, may be removed): build the
            simplified tables in a throwaway on-disk DuckDB with a memory cap so peak RAM
            during generation stays bounded, instead of in the map's in-memory connection.
        :type ram_bounded: bool
        :param parse_dates: {column: strptime format} for date/time string columns whose
            format can't be safely auto-detected, e.g. {'when': '%d/%m/%Y'}. ISO-8601
            strings are detected automatically and don't need this.
        :type parse_dates: dict
        :param simplification: a SimplificationPolicy deciding how much to simplify per
            zoom (see map_package.map.simplification). Defaults to DensityPolicy, whose
            aggressiveness scales continuously with the dataset's spatial density.
        :type simplification: SimplificationPolicy
        """

        if storage == 'auto':
            # points -> cube (aggregates + filters); lines/polygons -> single-aggregate
            # (keeps geometry so fill/line layers render). Both parquet-backed / streamable.
            storage = 'cube_parquet' if looks_point_like(df) else 'parquet'

        if storage == 'parquet':
            self.sources[name] = ParquetSource(name, self.duckdb_con, df, ram_bounded=ram_bounded,
                                               parse_dates=parse_dates, simplification=simplification)
        elif storage == 'cube':
            self.sources[name] = CubeSource(name, self.duckdb_con, df, dimensions=dimensions,
                                            parse_dates=parse_dates, simplification=simplification)
        elif storage == 'cube_parquet':
            self.sources[name] = CubeParquetSource(name, self.duckdb_con, df, dimensions=dimensions,
                                                   ram_bounded=ram_bounded, parse_dates=parse_dates,
                                                   simplification=simplification)
        else:
            self.sources[name] = DuckDBSource(name, self.duckdb_con, df,
                                              parse_dates=parse_dates, simplification=simplification)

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
                # start with an empty relation carrying the real get_data schema, so
                # get_data_in_bounds always returns a (lazy) DuckDBPyRelation - the same
                # type the view/filter refetch paths produce - rather than a polars frame.
                self.data_in_bounds[name] = self.sources[name].get_data(0, GLOBAL_MAP_BOUNDS_WKT).limit(0)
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
                    filter_sql = self._build_source_filter_sql(source_name, self.current_zoom)
                    weight_sql = self._build_time_weight_sql(source_name, self.current_zoom)
                    if self.current_zoom > self.sources[source_name].min_zoom_simplified:
                        data = self.sources[source_name].get_data(
                            self.current_zoom,
                            self.bounds_wkt,
                            filter_sql,
                            weight_sql,
                        )
                        self.update_layer_data(source_name, data)
                        self.data_in_bounds[source_name] = data
                    else:
                        if (self.current_zoom <= self.sources[source_name].min_zoom_simplified) and (self.prev_zoom is not None) and (self.prev_zoom > self.sources[source_name].min_zoom_simplified):
                            data = self.sources[source_name].get_data(
                                self.current_zoom,
                                GLOBAL_MAP_BOUNDS_WKT,
                                filter_sql,
                                weight_sql,
                            )
                            self.update_layer_data(source_name, data)

                        data = self.sources[source_name].get_data(
                            self.current_zoom,
                            self.bounds_wkt,
                            filter_sql,
                            weight_sql,
                        )
                        self.data_in_bounds[source_name] = data
                        

        
        # TODO: and have a bound selectable source
        # if self.bounds_wkt != self.old_bounds_wkt:
        #     self._update_selection_data()
        #     for polygon_id in self.drawn_polygons:
        #         self._update_selection_data(polygon_id=polygon_id)

        self.old_bounds_wkt = self.bounds_wkt
        self.prev_zoom = self.current_zoom


    def add_layer(self, source_name: str, layer_type: str, layer_name: str = None,
                  properties: dict = None, maplibre_filter: list = None):
        """
        Add a layer for a data source. Generic, low-level entry point; the per-type helpers
        (add_circle_layer / add_line_layer / add_fill_layer / add_fill_extrusion_layer /
        add_text_layer / add_heatmap_layer / add_geometry_layer) are the friendly way in.

        layer_type is one of: 'fill', 'fill extrusion', 'line', 'circle', 'heatmap', 'text'.

        :param source_name: The source to use for the layer.
        :param layer_type: Which layer type to use.
        :param layer_name: Identifier for the layer ('_n' suffix added if it clashes).
        :param properties: Optional {property: {'value':.., 'by':..}} to set on the layer
            before it's rendered (property names are layer-specific, e.g. 'radius', 'width',
            'color', 'opacity', 'height'). None entries are ignored.
        :param maplibre_filter: Optional static maplibre filter expression baked into the
            layer (e.g. a geometry-type filter, see add_geometry_layer).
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
        self._apply_layer_properties(layer, properties)
        layer.maplibre_filter = maplibre_filter

        self.layers[source_name][layer_name] = layer
        return layer  # so subclasses (e.g. MarimoMap) can add it straight to a live widget

    @staticmethod
    def _apply_layer_properties(layer, properties: dict):
        """Set {property: {'value':.., 'by':..}} on a layer, skipping None entries."""
        for prop, cfg in (properties or {}).items():
            if cfg is None:
                continue
            if prop not in layer.properties:
                raise ValueError(
                    f"'{type(layer).__name__}' has no '{prop}' property (has: {sorted(layer.properties)})"
                )
            if cfg.get("value") is not None:
                layer.properties[prop]["value"] = cfg["value"]
            if cfg.get("by") is not None:
                layer.properties[prop]["by"] = cfg["by"]

    def add_circle_layer(self, source_name: str, *, color=None, color_by=None, opacity=None,
                         size=None, size_by=None, name: str = None):
        """
        A circle (point) layer. `color` is a colormap name or a solid colour; `*_by` names a
        column to drive that channel (categorical -> distinct colours, numeric -> gradient /
        graded size). `size` is the base circle radius.
        """
        return self.add_layer(source_name, "circle", name, properties={
            "color": {"value": color, "by": color_by},
            "opacity": {"value": opacity},
            "radius": {"value": size, "by": size_by},
        })

    def add_line_layer(self, source_name: str, *, color=None, color_by=None, opacity=None,
                       width=None, width_by=None, name: str = None):
        """A line layer. `width` is the base line width; `width_by` grades it by a column."""
        return self.add_layer(source_name, "line", name, properties={
            "color": {"value": color, "by": color_by},
            "opacity": {"value": opacity},
            "width": {"value": width, "by": width_by},
        })

    def add_fill_layer(self, source_name: str, *, color=None, color_by=None, opacity=None,
                       name: str = None):
        """A polygon fill layer."""
        return self.add_layer(source_name, "fill", name, properties={
            "color": {"value": color, "by": color_by},
            "opacity": {"value": opacity},
        })

    def add_fill_extrusion_layer(self, source_name: str, *, color=None, color_by=None, opacity=None,
                                 height=None, height_by=None, name: str = None):
        """A 3D extruded polygon layer. `height` is the base extrusion height (metres);
        `height_by` grades it by a column."""
        return self.add_layer(source_name, "fill extrusion", name, properties={
            "color": {"value": color, "by": color_by},
            "opacity": {"value": opacity},
            "height": {"value": height, "by": height_by},
        })

    def add_text_layer(self, source_name: str, *, text_by=None, color=None, color_by=None,
                       opacity=None, size=None, size_by=None, name: str = None):
        """A text/symbol layer. `text_by` is the column to label each feature with; `size` is
        the base font size."""
        return self.add_layer(source_name, "text", name, properties={
            "field": {"by": text_by},
            "color": {"value": color, "by": color_by},
            "opacity": {"value": opacity},
            "size": {"value": size, "by": size_by},
        })

    def add_heatmap_layer(self, source_name: str, *, color=None, opacity=None,
                          weight=None, weight_by=None, size=None, name: str = None):
        """A heatmap layer. `color` is the density colormap; `weight`/`weight_by` set each
        point's contribution; `size` is the heatmap radius."""
        return self.add_layer(source_name, "heatmap", name, properties={
            "color": {"value": color},
            "opacity": {"value": opacity},
            "weight": {"value": weight, "by": weight_by},
            "radius": {"value": size},
        })

    # geom_type values (from duckdb ST_GeometryType) grouped by what should render them
    _POINT_TYPES = ["POINT", "MULTIPOINT"]
    _LINE_TYPES = ["LINESTRING", "MULTILINESTRING"]
    _POLYGON_TYPES = ["POLYGON", "MULTIPOLYGON"]

    def add_geometry_layer(self, source_name: str, *, color=None, color_by=None, opacity=None,
                           size=None, size_by=None, width=None, width_by=None, name: str = None):
        """
        Render a mixed-geometry source with the right layer per geometry type, in one call:
        polygons get a fill, lines get a line, and points get circles - each a real sublayer
        filtered by the feature's geom_type. The LINE sublayer also covers polygons, so
        polygon OUTLINES and line features share the same `width`. Returns a dict of the
        created sublayers keyed 'fill'/'line'/'circle'.

        Handy when a source has more than one geometry type (or when you don't want to think
        about which layer type to pick). All the styling args apply to whichever sublayers
        use them (e.g. `width` -> lines + polygon outlines, `size` -> point circles).
        """
        base = name or f"{source_name}_geometry"

        def in_types(types):
            return ["in", ["get", "geom_type"], ["literal", types]]

        return {
            "fill": self.add_layer(
                source_name, "fill", f"{base}_fill",
                properties={"color": {"value": color, "by": color_by}, "opacity": {"value": opacity}},
                maplibre_filter=in_types(self._POLYGON_TYPES),
            ),
            # lines AND polygon outlines, so line width is consistent across both
            "line": self.add_layer(
                source_name, "line", f"{base}_line",
                properties={"color": {"value": color, "by": color_by}, "opacity": {"value": opacity},
                            "width": {"value": width, "by": width_by}},
                maplibre_filter=in_types(self._LINE_TYPES + self._POLYGON_TYPES),
            ),
            "circle": self.add_layer(
                source_name, "circle", f"{base}_circle",
                properties={"color": {"value": color, "by": color_by}, "opacity": {"value": opacity},
                            "radius": {"value": size, "by": size_by}},
                maplibre_filter=in_types(self._POINT_TYPES),
            ),
        }

    def add_filter(self, source_name: str, col: str, filter_name: str = None, filter_type: str = None,
                   client_side: bool = False):
        """
        Add a filter to a (non-dynamic) data source. All layers on that source are filtered.

        :param source_name: The source to filter.
        :param col: The column to filter on.
        :param filter_name: Identifier for the filter; auto-generated (with a '_n' suffix if
            it clashes) when omitted.
        :param filter_type: 'range' (numeric/timestamp) or 'multiselect' (categorical). When
            None it is inferred from the column's scanned type (its default_filter_type).
        :param client_side: False (default) applies the filter server-side - a change
            re-fetches the re-aggregated data, so aggregated styling stays correct. True
            applies it as an instant client-side maplibre filter (no refetch, can't
            re-aggregate) - correct only at full-resolution zoom.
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
        filter.client_side = client_side
        self.filters[source_name][filter_name] = filter

    def _create_maplibre_map(self):
        """
        Create the Maplibre map widget and add all configured sources/layers. Split into
        _create_maplibre_shell() + _populate_maplibre_map() so frontends that need the widget
        to exist before sources are added (e.g. MarimoMap, which IS the widget) can create
        the shell up front and populate it at render time.
        """
        self._create_maplibre_shell()
        self._populate_maplibre_map()

    def _create_maplibre_shell(self):
        """Create an empty Maplibre widget (projection, controls, draw) with no data yet."""
        self.m: MaplibreMap = MaplibreMap(
            MapOptions(
                style=Carto.DARK_MATTER_NOLABELS if self.theme == "dark" else Carto.VOYAGER_NOLABELS
            ),
            height=500
        )

        # NOTE: Potential bug in py-maplibre, messages like set-projection sometimes dont get set
        # when we create the map object, unless we set this to False. With the queue off,
        # add_call appends to the synced `calls` trait, so sources added before the frontend
        # mounts still arrive (this is what makes shell-then-populate work).
        self.m._use_message_queue = False

        self.m.set_projection(type="vertical-perspective")
        self.m.add_control(FullscreenControl())
        self.m.add_mapbox_draw()

    def _populate_maplibre_map(self):
        """Add the configured sources/layers to the (already created) Maplibre widget."""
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

        # Each filter is routed by its `client_side` flag (set in add_filter):
        #  - server-side filters (default): applied in the SQL of _rerender_source, which
        #    re-fetches the re-aggregated data and re-styles the layer (correct on aggregated
        #    views).
        #  - client-side filters: applied only as a maplibre set_filter (instant hide, no
        #    re-aggregation - full-res only).
        self._apply_client_side_filter(source_name)

        # _rerender_source applies only the SERVER-side filters' SQL; it also refreshes
        # data_in_bounds with the filtered relation, so the bounds selection stays a lazy
        # DuckDBPyRelation.
        self._rerender_source(source_name)

        for polygon_id in self.drawn_polygons:
            self._update_selection_data(source_name=source_name, polygon_id=polygon_id)

        self.bound_updated_needed = True
        self.polygon_selection_update_needed = True

    def _apply_client_side_filter(self, source_name: str):
        """
        Push the source's CLIENT-SIDE filters (filter.client_side == True) to maplibre as a
        set_filter expression - an instant browser-side hide, no refetch. Server-side
        filters are excluded here (they act via _rerender_source's SQL). A no-op ['all']
        when there are no client-side filters, which also clears any previously set one.
        """
        maplibre_filters = ['all']
        for filter in self.filters[source_name].values():
            if filter.client_side:
                maplibre_filters.append(filter.to_maplibre_property())
        for layer_name in self.layers[source_name]:
            self.m.set_filter(layer_name, maplibre_filters)

    def _rerender_source(self, source_name: str):
        """
        Re-fetch a source's data at the current zoom/bounds with the current filters
        applied, and push it to its layers. Used when a filter changes (bounds/zoom
        unchanged) so the map updates immediately instead of on the next map move.
        """
        source = self.sources.get(source_name)
        if not isinstance(source, DuckDBSource):
            return

        zoom = self.current_zoom if self.current_zoom is not None else 0
        # past the simplified levels we cull to the viewport; zoomed out we fetch globally,
        # matching _handle_view_update so the whole (aggregated) world stays visible.
        if zoom > source.min_zoom_simplified and self.bounds_wkt:
            bounds_wkt = self.bounds_wkt
        else:
            bounds_wkt = GLOBAL_MAP_BOUNDS_WKT

        data = source.get_data(
            zoom, bounds_wkt,
            self._build_source_filter_sql(source_name, zoom),
            self._build_time_weight_sql(source_name, zoom),
        )
        self.update_layer_data(source_name, data)
        if source_name in self.data_in_bounds:
            self.data_in_bounds[source_name] = data

    def _build_source_filter_sql(self, source_name: str, zoom: int | float, include_client_side: bool = False):
        """
        Combine filter SQL conditions for one source with 'AND', as applied to the table
        `zoom` fetches (via source.render_filter_condition, so e.g. the cube can widen a
        bucketed-timestamp range to whole buckets on aggregated tables).

        By default only SERVER-side filters are included - this is the render path, where
        client-side filters act via the maplibre set_filter instead. Selection queries pass
        include_client_side=True: a selection is a data query, so it should honour every
        active filter (client-side ones have a valid SQL condition too).
        """
        source = self.sources[source_name]
        sql_filter_string = ""
        for filter in self.filters[source_name].values():
            if filter.client_side and not include_client_side:
                continue
            sql_filter_string += f"AND {source.render_filter_condition(filter, zoom)}\n"
        return sql_filter_string

    def _build_time_weight_sql(self, source_name: str, zoom: int | float, include_client_side: bool = False) -> str:
        """
        A per-row SQL weight for aggregating sources (the cube), = product of each filter's
        render_time_weight. Scales a bucket's aggregated count by the fraction the selection
        covers, so a sub-bucket time selection contributes proportionally rather than the
        whole bucket. "1.0" when nothing weights (the common case).
        """
        source = self.sources[source_name]
        weights = []
        for filter in self.filters[source_name].values():
            if filter.client_side and not include_client_side:
                continue
            w = source.render_time_weight(filter, zoom)
            if w != "1.0":
                weights.append(w)
        return " * ".join(weights) if weights else "1.0"
        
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
        from map_package.map.bundle import write_bundle
        return write_bundle(self, path)

    def _selection_query(self, source_name: str, selection_geom_sql: str, full_resolution: bool) -> DuckDBPyRelation:
        """
        A lazy relation of a source's data intersecting `selection_geom_sql` (a SQL
        geometry expression), clipped to it, with the source's filters applied. Reads the
        full-resolution base table when full_resolution, else the current-zoom
        approximation. Geometry is returned as WKT text (this is the selection shape).
        """
        source = self.sources[source_name]
        if not isinstance(source, DuckDBSource):
            raise ValueError(f"Selection not supported for source type: {type(source).__name__}")

        zoom = _FULL_RES_ZOOM if full_resolution else (self.current_zoom if self.current_zoom is not None else 0)
        table = source.table_to_fetch(zoom)

        # a selection honours EVERY active filter (client-side ones too - see
        # _build_source_filter_sql), since it's a data query, not a render
        sql_filter_string = self._build_source_filter_sql(source_name, zoom, include_client_side=True)

        # kept lazy (a DuckDBPyRelation) so callers materialize with .pl()/.df() only when
        # needed - possibly after chaining further filtering onto it.
        return self.duckdb_con.sql(f"""
            SELECT
                * EXCLUDE (geom, centroid),
                ST_AsText(ST_Intersection(geom, {selection_geom_sql})) AS geom,
                ST_AsText(ST_Centroid(ST_Intersection(geom, {selection_geom_sql}))) AS centroid
            FROM {table}
            WHERE ST_Intersects(geom, {selection_geom_sql})
            {sql_filter_string}
        """)

    def _build_polygon_selection(self, source_name: str, polygon_id: str, full_resolution: bool) -> DuckDBPyRelation:
        """Selection for one drawn polygon. Intersects the polygon only (NOT the viewport
        bounds), so the result is stable as the map is panned/zoomed."""
        poly = f"ST_GeomFromText('{self.drawn_polygons[polygon_id]}')"
        return self._selection_query(source_name, poly, full_resolution)

    def _update_selection_data(self, source_name: str = None, polygon_id: str = None):
        """
        Refresh the cached polygon selection(s) after something that changes their contents
        (a polygon drawn/edited, or a filter changed). Stores the default full-resolution,
        viewport-independent relation; get_data_in_polygon(..., full_resolution=False)
        recomputes the current-zoom approximation on demand instead.

        Bound selections aren't cached here - they're maintained as the current-zoom
        approximation in data_in_bounds by the view-update / filter-refetch path (and
        get_data_in_bounds(..., full_resolution=True) recomputes full-res on demand).
        """
        if polygon_id is None:
            return

        sources_to_update = self.polygon_selectable_sources
        if source_name is not None:
            if source_name not in self.polygon_selectable_sources:
                return
            sources_to_update = [source_name]

        for source in sources_to_update:
            self.data_in_drawn_polygons[source][polygon_id] = self._build_polygon_selection(
                source, polygon_id, full_resolution=True
            )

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
        
    def _empty_selection_relation(self, source_name: str, full_resolution: bool = True) -> DuckDBPyRelation:
        """
        A 0-row DuckDBPyRelation with the exact schema a polygon selection produces.
        Returned when nothing is selected so callers get an empty frame with the right
        columns/types (via .pl()/.df()) instead of None - no 0-row guards needed
        downstream. The geometry content is irrelevant (WHERE 1=0), so we skip the
        intersection clip; only the column names/types matter (they differ between the
        full-resolution base table and a zoom approximation, so match the resolution).
        """
        source = self.sources[source_name]
        if not isinstance(source, DuckDBSource):
            raise ValueError(f"Selection not supported for source type: {type(source).__name__}")
        zoom = _FULL_RES_ZOOM if full_resolution else (self.current_zoom if self.current_zoom is not None else 0)
        table = source.table_to_fetch(zoom)
        return self.duckdb_con.sql(f"""
            SELECT
                * EXCLUDE (geom, centroid),
                ST_AsText(geom) AS geom,
                ST_AsText(ST_Centroid(geom)) AS centroid
            FROM {table}
            WHERE 1=0
        """)

    def _union_polygon_selection(self, source_name: str, polygon_ids, full_resolution: bool) -> DuckDBPyRelation:
        """UNION ALL the per-polygon selection relations (empty relation if none)."""
        rel = None
        for polygon_id in polygon_ids:
            r = self.get_data_in_polygon(source_name, polygon_id, full_resolution=full_resolution)
            rel = r if rel is None else rel.union(r)
        return rel if rel is not None else self._empty_selection_relation(source_name, full_resolution)

    def get_data_in_polygon(self, source_name: str, polygon_id: str, full_resolution: bool = True) -> DuckDBPyRelation:
        """
        Return the data that intersects a specific drawn polygon on the map, as a lazy
        DuckDBPyRelation (materialize with .pl()/.df() when needed). Only for sources
        created by add_data() with 'polygon' in 'selected_by'.

        The polygon selection intersects the drawn polygon only (not the viewport), so it
        is stable as you pan/zoom.

        :param source_name: Which data source
        :type source_name: str
        :param polygon_id: The id of the drawn polygon (see self.drawn_polygons).
        :type polygon_id: str
        :param full_resolution: True (default) selects from the underlying full-resolution
            data; False selects from the current-zoom approximation (aggregated) instead.
        :type full_resolution: bool
        :rtype: DuckDBPyRelation
        """
        if source_name not in self.polygon_selectable_sources:
            raise ValueError(f'{source_name} was not set as a polygon-selectable source.')
        if polygon_id not in self.drawn_polygons:
            raise ValueError(f'Missing data for the polygon id: {polygon_id}')
        # the full-res selection is cached (and kept current by _update_selection_data on
        # draw/filter changes); the approximation is cheap to build lazily on demand
        if full_resolution:
            cached = self.data_in_drawn_polygons[source_name].get(polygon_id)
            if cached is not None:
                return cached
        return self._build_polygon_selection(source_name, polygon_id, full_resolution)

    def get_data_in_polygons(self, source_name: str = None, polygon_ids: list[str] | set[str] = None,
                             full_resolution: bool = True) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
        """
        Return the data that intersects ANY drawn polygons on the map, as a lazy
        DuckDBPyRelation (or a dict of them, keyed by source, if source_name is None).
        Only for sources created by add_data() with 'polygon' in 'selected_by'. When
        nothing is selected the relation has 0 rows but the correct schema.

        :param source_name: Which data source (optional; all polygon-selectable if omitted)
        :type source_name: str
        :param polygon_ids: Optional subset of polygons to consider (see self.drawn_polygons).
        :type polygon_ids: list[str] | set[str]
        :param full_resolution: select from full-resolution data (default) vs the current-zoom
            approximation. See get_data_in_polygon.
        :type full_resolution: bool
        :rtype: DuckDBPyRelation | dict[str, DuckDBPyRelation]
        """

        if len(self.polygon_selectable_sources) == 0:
            raise ValueError("To use this function, you need to create at least 1 source via self.add_data(..., selected_by='polygon')")

        if polygon_ids is None:
            polygon_ids = list(self.drawn_polygons.keys())

        if source_name is not None:
            if source_name not in self.polygon_selectable_sources:
                raise ValueError(f'{source_name} was not set as a polygon-selectable source.')
            return self._union_polygon_selection(source_name, polygon_ids, full_resolution)

        return {s: self._union_polygon_selection(s, polygon_ids, full_resolution) for s in self.polygon_selectable_sources}

    def get_data_in_selected_polygons(self, source_name: str = None, full_resolution: bool = True) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
        """
        Like get_data_in_polygons but restricted to the SELECTED drawn polygons. Returns a
        lazy DuckDBPyRelation (or a dict of them if source_name is None).

        :param source_name: Which data source (optional)
        :type source_name: str
        :param full_resolution: select from full-resolution data (default). See get_data_in_polygon.
        :type full_resolution: bool
        :rtype: DuckDBPyRelation | dict[str, DuckDBPyRelation]
        """
        return self.get_data_in_polygons(source_name, polygon_ids=self.selected_polygon_ids, full_resolution=full_resolution)

    def get_data_in_not_selected_polygons(self, source_name: str = None, full_resolution: bool = True) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
        """
        Like get_data_in_polygons but restricted to the NOT-SELECTED drawn polygons. Returns
        a lazy DuckDBPyRelation (or a dict of them if source_name is None).

        :param source_name: Which data source (optional)
        :type source_name: str
        :param full_resolution: select from full-resolution data (default). See get_data_in_polygon.
        :type full_resolution: bool
        :rtype: DuckDBPyRelation | dict[str, DuckDBPyRelation]
        """
        return self.get_data_in_polygons(source_name, polygon_ids=self.not_selected_polygon_ids, full_resolution=full_resolution)

    def get_data_in_bounds(self, source_name: str = None, full_resolution: bool = False) -> DuckDBPyRelation | dict[str, DuckDBPyRelation]:
        """
        Return the data visible in the map - i.e. the data whose geometries intersect the
        current map bounds - as a lazy DuckDBPyRelation (or a dict of them, keyed by
        source, if source_name is None). Only for sources created by add_data() with
        'bounds' in 'selected_by'. When nothing is in view the relation has 0 rows but the
        correct schema.

        :param source_name: Which data source (optional; all bound-selectable if omitted)
        :type source_name: str
        :param full_resolution: False (default) returns the current-zoom approximation
            already maintained for rendering (cheap - the point of bounds selection is
            "what's on screen", and at whole-world zoom the full data could be enormous);
            True re-queries the underlying full-resolution data in the current bounds.
        :type full_resolution: bool
        :rtype: DuckDBPyRelation | dict[str, DuckDBPyRelation]
        """

        if source_name is None:
            return {s: self.get_data_in_bounds(s, full_resolution=full_resolution) for s in self.bound_selectable_sources}

        if source_name not in self.bound_selectable_sources:
            raise ValueError(f'{source_name} was not set as a bound-selectable source.')

        if not full_resolution:
            return self.data_in_bounds[source_name]

        bounds_wkt = self.bounds_wkt or GLOBAL_MAP_BOUNDS_WKT
        # a full-resolution bounds selection honours every active filter (incl. client-side);
        # full-res needs no time weighting (raw ts is exact), so weight is "1.0" there
        return self.sources[source_name].get_data(
            _FULL_RES_ZOOM, bounds_wkt,
            self._build_source_filter_sql(source_name, _FULL_RES_ZOOM, include_client_side=True),
            self._build_time_weight_sql(source_name, _FULL_RES_ZOOM, include_client_side=True),
        )

    def get_data_in_bounds_polars(self, source_name: str, full_resolution: bool = False) -> pl.DataFrame:
        """
        Convenience wrapper around get_data_in_bounds that materializes to polars (0 rows
        with the correct schema when nothing is in view).

        :param source_name: Which data source
        :type source_name: str
        :param full_resolution: see get_data_in_bounds.
        :type full_resolution: bool
        :rtype: pl.DataFrame
        """
        return self.get_data_in_bounds(source_name, full_resolution=full_resolution).pl()
