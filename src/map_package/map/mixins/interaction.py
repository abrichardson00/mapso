"""InteractionMixin: interaction methods for Map (see map.py). Mixed into Map; relies on the
shared instance state set up in Map.__init__."""
import numpy as np
from copy import deepcopy
from typing import Callable
from map_package.map.sources import ParquetSource
from map_package.map.helpers import maplibre_bounds_to_wkt, geojson_polygon_to_wkt, GLOBAL_MAP_BOUNDS_WKT
from map_package.map.config import FULL_RES_ZOOM as _FULL_RES_ZOOM
from map_package.logs import LOGGER


class InteractionMixin:

    def _handle_view_update(self, new_zoom: float, new_bounds_wkt: str):
        self.bounds_wkt = new_bounds_wkt
        self.current_zoom = new_zoom

        if self.bounds_wkt != self.old_bounds_wkt: 
            for source_name in self.sources: 
                if isinstance(self.sources[source_name], ParquetSource):
                    
                    LOGGER.debug("zoom %s -> %s", self.prev_zoom, self.current_zoom)
                    filter_sql = self._build_source_filter_sql(source_name, self.current_zoom)
                    weight_sql = self._build_time_weight_sql(source_name, self.current_zoom)
                    # raw (un-widened) filter for the full-resolution / selective-fallback path
                    raw_filter_sql = self._build_source_filter_sql(source_name, _FULL_RES_ZOOM)
                    if self.current_zoom > self.sources[source_name].min_zoom_simplified:
                        data = self.sources[source_name].get_data(
                            self.current_zoom,
                            self.bounds_wkt,
                            filter_sql,
                            weight_sql,
                            raw_filter_sql,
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
                                raw_filter_sql,
                            )
                            self.update_layer_data(source_name, data)

                        data = self.sources[source_name].get_data(
                            self.current_zoom,
                            self.bounds_wkt,
                            filter_sql,
                            weight_sql,
                            raw_filter_sql,
                        )
                        self.data_in_bounds[source_name] = data
                        

        
        # TODO: and have a bound selectable source
        # if self.bounds_wkt != self.old_bounds_wkt:
        #     self._update_selection_data()
        #     for polygon_id in self.drawn_polygons:
        #         self._update_selection_data(polygon_id=polygon_id)

        self.old_bounds_wkt = self.bounds_wkt
        self.prev_zoom = self.current_zoom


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
