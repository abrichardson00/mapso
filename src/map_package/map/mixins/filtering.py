"""FilteringMixin: filtering methods for Map (see map.py). Mixed into Map; relies on the
shared instance state set up in Map.__init__."""
from map_package.map.filters import FILTER_TYPES_DICT
from map_package.map.sources import ParquetSource, DynamicDataFrameSource
from map_package.map.helpers import GLOBAL_MAP_BOUNDS_WKT
from map_package.map.config import FULL_RES_ZOOM as _FULL_RES_ZOOM


class FilteringMixin:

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
        if not isinstance(source, ParquetSource):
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
            self._build_source_filter_sql(source_name, _FULL_RES_ZOOM),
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
