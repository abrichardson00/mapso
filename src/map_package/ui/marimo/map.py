import marimo as mo
import numpy as np
from map.helpers import maplibre_bounds_to_wkt, geojson_polygon_to_wkt
from map import Map as MapBase
from map.sources import DuckDBSource


class Map(MapBase):
    """
    A map widget for Marimo notebooks.
    """

    def __init__(self):
        super().__init__()
        self.widget = None

    def show(self) -> mo.ui.anywidget:
        """
        Return the anywidget map for displaying.
        
        :param self: Description
        :return: Description
        :rtype: anywidget
        """
        self._create_maplibre_map()
        self.widget = mo.ui.anywidget(self.m)
        self.widget.observe(self.handle_update, names=[
            "view_state", 
            "clicked", 
            "draw_features_created", 
            "draw_features_updated",
            "draw_features_deleted", 
            "draw_features_selected"
        ])
        return self.widget
    
    def handle_update(self, widget_state: dict):
        """
        Gets called automatically by the widget via 
        self.widget.observe(self.handle_update, names=['view_state'])
        """
        # map view bounds ------------------------------------------------------------------------
        if widget_state["type"] == "change" and widget_state["name"] == "view_state":
            bounds_wkt = maplibre_bounds_to_wkt(widget_state["new"]["bounds"])
            new_zoom = widget_state["new"]["zoom"]
            self._handle_view_update(new_zoom, bounds_wkt)
            
            # self.bounds_wkt = maplibre_bounds_to_wkt(widget_state["new"]["bounds"])
            # self.current_zoom = widget_state['new']['zoom']
            # 
            # if self.bounds_wkt != self.old_bounds_wkt: 
            #     for source_name in self.sources: 
            #         if isinstance(self.sources[source_name], DuckDBSource):
            #             data = self.sources[source_name].get_data(self.current_zoom, self.bounds_wkt)
            #             self.update_layer_data(source_name, data)
            #             # TODO: if bound selectable, update.
            # 
            # # TODO: and have a bound selectable source
            # if self.bounds_wkt != self.old_bounds_wkt:
            #     self._update_selection_data()
            #     for polygon_id in self.drawn_polygons:
            #         self._update_selection_data(polygon_id=polygon_id)

        # clicks on the map -----------------------------------------------------------------------
        if widget_state["type"] == "change" and widget_state["name"] == "clicked":
            self.new_click = np.array([widget_state["new"]["lng"], widget_state["new"]["lat"]])

            self.old_click = np.array([181, 91])
            if "old" in widget_state:
                if len(widget_state["old"]) > 0:
                    self.old_click = np.array([widget_state["old"]["lng"], widget_state["old"]["lat"]])

        # drawing polygons ------------------------------------------------------------------------
        if widget_state["type"] == "change" and (widget_state["name"] == "draw_features_created"):
            for created in widget_state["new"]:
                if created["id"] not in self.drawn_polygons:
                    self.drawn_polygons[created["id"]] = geojson_polygon_to_wkt(created["geometry"])
                    self._update_selection_data(polygon_id=created["id"])

        if widget_state["type"] == "change" and (widget_state["name"] == "draw_features_updated"):
            for updated in widget_state["new"]:
                self.drawn_polygons[updated["id"]] = geojson_polygon_to_wkt(updated["geometry"])
                self._update_selection_data(polygon_id=updated["id"])

        if widget_state["type"] == "change" and (widget_state["name"] == "draw_features_deleted"):
            for deleted in widget_state["new"]:
                if deleted["id"] in self.drawn_polygons:
                    self.delete_polygon_selection_data(deleted["id"])

        if widget_state["type"] == "change" and ((widget_state["name"] == "draw_features_selected") or widget_state["name"] == 'draw_features_created'): 
            # I think sometimes a 'created' event also changes the selection without being a 'selected' event, so 
            # run this logic here for 'created' too
            self.selected_polygon_ids = set()
            self.not_selected_polygon_ids = set()
            for selected in widget_state["new"]:
                self.selected_polygon_ids.add(selected["id"])
                if selected["id"] not in self.drawn_polygons:
                    self.drawn_polygons[selected["id"]] = geojson_polygon_to_wkt(selected["geometry"])
                    self._update_selection_data(polygon_id=selected["id"])
            for polygon_id in self.drawn_polygons:
                if polygon_id not in self.selected_polygon_ids:
                    self.not_selected_polygon_ids.add(polygon_id)
