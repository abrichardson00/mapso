"""FilteringMixin: filtering methods for Map (see map.py). Mixed into Map; relies on the
shared instance state set up in Map.__init__."""
from mapso.logs import LOGGER
from mapso.map.config import FULL_RES_ZOOM as _FULL_RES_ZOOM
from mapso.map.filters import FILTER_TYPES_DICT
from mapso.map.helpers import (
    GLOBAL_MAP_BOUNDS_WKT,
    bounds_numbers_to_wkt,
    buffer_bounds_numbers,
    wkt_bounds_to_numbers,
)
from mapso.map.sources import DynamicDataFrameSource, ParquetSource


class FilteringMixin:

    def add_filter(self, source_name: str, col: str, filter_name: str | None = None, filter_type: str | None = None,
                   client_side: bool = False, label: str | None = None):
        """
        Add a filter to a (non-dynamic) data source. All layers on that source are filtered.

        There is at most ONE filter per (source, column, filter type): its name is
        {source_name}_{col}_{filter_type}, and re-adding an existing filter is a no-op, so
        re-running a notebook cell doesn't pile up _2/_3 duplicates. Pass an explicit
        filter_name to keep a filter under a different name.

        :param source_name: The source to filter.
        :param col: The column to filter on.
        :param filter_name: Identifier for the filter; defaults to
            {source_name}_{col}_{filter_type}. If a filter with this name already exists
            this is a no-op (the existing filter is returned).
        :param filter_type: 'range' (numeric/timestamp) or 'multiselect' (categorical). When
            None it is inferred from the column's scanned type (its default_filter_type).
        :param client_side: False (default) applies the filter server-side - a change
            re-fetches the re-aggregated data, so aggregated styling stays correct. True
            applies it as an instant client-side maplibre filter (no refetch, can't
            re-aggregate) - correct only at full-resolution zoom.
        :param label: the heading of the filter's control (``controls()``); default
            "{source_name} · {col}".
        """

        if col not in self.sources[source_name].columns:
            raise KeyError(f"{source_name!r} has no column {col!r} to filter on (its columns: "
                           f"{sorted(self.sources[source_name].columns)})")
        if filter_type is None: 
            if 'default_filter_type' in self.sources[source_name].columns[col]:
                filter_type = self.sources[source_name].columns[col]['default_filter_type']
            else: 
                raise ValueError(f"No filter type provided, and no default_filter_type inferred for {source_name}")

        if isinstance(self.sources[source_name], DynamicDataFrameSource): 
            raise ValueError("Tried to add a filter to a dynamic data source. This isn't supported")
        
        if filter_name is None or filter_name == "":
            filter_name = f"{source_name}_{col}_{filter_type}"

        if filter_name in self.filters[source_name]:
            LOGGER.info("add_filter %r: %r already exists, no-op", source_name, filter_name)
            return self.filters[source_name][filter_name]

        filter = FILTER_TYPES_DICT[filter_type](self.sources[source_name], col, filter_name)
        filter.client_side = client_side
        filter.label = label
        self.filters[source_name][filter_name] = filter
        return filter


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

        # synced controls: mirror the filter into its control, re-count the others
        # (crossfilter), notify listeners (ControlsMixin)
        self._after_filter_change(source_name, filter_name)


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


    def _source_filter_signature(self, source_name: str):
        """
        A hashable fingerprint of a source's SERVER-side filters. Client-side filters are
        excluded: they act via the maplibre set_filter and never affect fetched data, so
        they shouldn't invalidate data caches.
        """
        return tuple(sorted(
            (f.signature() for f in self.filters[source_name].values()
             if not f.client_side and not f.is_noop()),
            key=lambda sig: sig[0],
        ))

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
        filter_sql = self._build_source_filter_sql(source_name, zoom)
        weight_sql = self._build_time_weight_sql(source_name, zoom)
        raw_filter_sql = self._build_source_filter_sql(source_name, _FULL_RES_ZOOM)

        if self._is_tiled(source_name):
            # vector tiles: a new tile version makes every view refetch under the new
            # filters; the bounds selection follows as for a view change
            self._invalidate_tiles(source_name)
            if self.bounds_wkt:
                self._tiled_view_update(source_name, filter_sql, weight_sql, raw_filter_sql,
                                        wkt_bounds_to_numbers(self.bounds_wkt))
            elif source_name in self.data_in_bounds:
                self.data_in_bounds[source_name] = source.get_data(
                    0, GLOBAL_MAP_BOUNDS_WKT, filter_sql, weight_sql, raw_filter_sql)
            return

        # whole-world view (or no view yet): re-fetch the (small) coarsest-tile world
        # dataset and refresh the world cache under the new filters; otherwise re-fetch
        # the buffered viewport, matching _handle_view_update.
        if source.renders_coarsest_tile(zoom) or not self.bounds_wkt:
            data = source.get_data(0, GLOBAL_MAP_BOUNDS_WKT, filter_sql, weight_sql, raw_filter_sql,
                                   labels=True)
            self._update_layer_data(source_name, data)
            self._refresh_world_cache(source_name)
            self.world_layer_active[source_name] = True
            self.render_state.pop(source_name, None)
            sel_plan = source.path_for_zoom(zoom)
        else:
            west, south, east, north = wkt_bounds_to_numbers(self.bounds_wkt)
            buffered = buffer_bounds_numbers(west, south, east, north, self.render_buffer_fraction)
            if buffered is None:  # antimeridian-crossing viewport: fetch globally
                bounds_wkt, buf = GLOBAL_MAP_BOUNDS_WKT, None
            else:
                bounds_wkt, buf = bounds_numbers_to_wkt(*buffered), buffered
            bbox = source.bbox_sql(bounds_wkt)
            plan = source.plan_render(zoom, bbox, filter_sql, raw_filter_sql)
            data = source.build_relation(*plan, bbox, filter_sql, weight_sql, raw_filter_sql,
                                         labels=True)
            self._update_layer_data(source_name, data)
            self.world_layer_active[source_name] = False
            self.render_state[source_name] = {"zoom": zoom, "buf": buf, "plan": plan}
            sel_plan = plan

        # bounds selection: the exact current viewport (or the world, before any view),
        # pinned to the render's file choice so it costs no count scans
        if source_name in self.data_in_bounds:
            sel_bbox = source.bbox_sql(self.bounds_wkt or GLOBAL_MAP_BOUNDS_WKT)
            self.data_in_bounds[source_name] = source.build_relation(
                *sel_plan, sel_bbox, filter_sql, weight_sql, raw_filter_sql)


    def _build_source_filter_sql(self, source_name: str, zoom: int | float, include_client_side: bool = False,
                                 exclude: str | None = None):
        """
        Combine filter SQL conditions for one source with 'AND', as applied to the table
        `zoom` fetches (via source.render_filter_condition, so e.g. the cube can widen a
        bucketed-timestamp range to whole buckets on aggregated tables).

        By default only SERVER-side filters are included - this is the render path, where
        client-side filters act via the maplibre set_filter instead. Selection queries pass
        include_client_side=True: a selection is a data query, so it should honour every
        active filter (client-side ones have a valid SQL condition too). `exclude` leaves
        one filter (by name) out - a control's crossfilter counts against the OTHER filters.
        """
        source = self.sources[source_name]
        sql_filter_string = ""
        for filter_name, filter in self.filters[source_name].items():
            if (filter.client_side and not include_client_side) or filter.is_noop() or filter_name == exclude:
                continue
            sql_filter_string += f"AND {source.render_filter_condition(filter, zoom)}\n"
        return sql_filter_string


    def _build_time_weight_sql(self, source_name: str, zoom: int | float, include_client_side: bool = False,
                               exclude: str | None = None) -> str:
        """
        A per-row SQL weight for aggregating sources (the cube), = product of each filter's
        render_time_weight. Scales a bucket's aggregated count by the fraction the selection
        covers, so a sub-bucket time selection contributes proportionally rather than the
        whole bucket. "1.0" when nothing weights (the common case).
        """
        source = self.sources[source_name]
        weights = []
        for filter_name, filter in self.filters[source_name].items():
            if (filter.client_side and not include_client_side) or filter.is_noop() or filter_name == exclude:
                continue
            w = source.render_time_weight(filter, zoom)
            if w != "1.0":
                weights.append(w)
        return " * ".join(weights) if weights else "1.0"
