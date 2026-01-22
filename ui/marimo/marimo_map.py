import marimo as mo
import numpy as np
from map.helpers import maplibre_bounds_to_wkt, geojson_polygon_to_wkt
from map.map import Map


class MarimoMap(Map):
    """
    A map widget
    """

    def __init__(self):
        super().__init__()
        self.widget = None

    def show(self):
        
        self.create_maplibre_map()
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
    
    def handle_update(self, widget_state):
        """
        Gets called automatically by the widget via 
        self.widget.observe(self.handle_update, names=['view_state'])
        """
        # map view bounds ------------------------------------------------------------------------
        if widget_state["type"] == "change" and widget_state["name"] == "view_state":
            self.bounds_wkt = maplibre_bounds_to_wkt(widget_state["new"]["bounds"])

            # TODO: I THINK THIS CAN BE REMOVED?
            self.old_bounds_wkt = ""
            if "old" in widget_state:
                if len(widget_state["old"]) > 0:
                    self.old_bounds_wkt = maplibre_bounds_to_wkt(widget_state["old"]["bounds"])

            self.current_zoom = widget_state['new']['zoom']

            if self.bounds_wkt != self.old_bounds_wkt:
                self.update_selection_data()
                for polygon_id in self.drawn_polygons:
                    self.update_selection_data(polygon_id=polygon_id)


        # clicks on the map -----------------------------------------------------------------------
        if widget_state["type"] == "change" and widget_state["name"] == "clicked":
            self.new_click = np.array([widget_state["new"]["lng"], widget_state["new"]["lat"]])

            self.old_click = np.array([181, 91])
            if "old" in widget_state:
                if len(widget_state["old"]) > 0:
                    self.old_click = np.array([widget_state["old"]["lng"], widget_state["old"]["lat"]])

        # drawing polygons ------------------------------------------------------------------------

        # TODO: !!!!!!!!!!!!!!!!!!!!! move some of this to functions in map.py for adding/deleting polygons

        if widget_state["type"] == "change" and (widget_state["name"] == "draw_features_created"):
            print("SDpoSDfposdfjspodjf")
            print(widget_state)
            for created in widget_state["new"]:
                if created["id"] not in self.drawn_polygons:
                    self.drawn_polygons[created["id"]] = geojson_polygon_to_wkt(created["geometry"])
                    self.update_selection_data(polygon_id=created["id"])

        if widget_state["type"] == "change" and (widget_state["name"] == "draw_features_updated"):
            for updated in widget_state["new"]:
                self.drawn_polygons[updated["id"]] = geojson_polygon_to_wkt(updated["geometry"])
                self.update_selection_data(polygon_id=updated["id"])

        if widget_state["type"] == "change" and (widget_state["name"] == "draw_features_deleted"):
            for deleted in widget_state["new"]:
                if deleted["id"] in self.drawn_polygons:
                    self.drawn_polygons.pop(deleted["id"])
                    self.selected_polygon_ids.discard(deleted["id"])
                    self.not_selected_polygon_ids.discard(deleted["id"])
                    self.delete_polygon_selection_data(deleted["id"])

        if widget_state["type"] == "change" and (widget_state["name"] == "draw_features_selected"):
            self.selected_polygon_ids = set()
            self.not_selected_polygon_ids = set()
            for selected in widget_state["new"]:
                self.selected_polygon_ids.add(selected["id"])
                if selected["id"] not in self.drawn_polygons:
                    self.drawn_polygons[selected["id"]] = geojson_polygon_to_wkt(selected["geometry"])
                    self.update_selection_data(polygon_id=selected["id"])
            for polygon_id in self.drawn_polygons:
                if polygon_id not in self.selected_polygon_ids:
                    self.not_selected_polygon_ids.add(polygon_id)

        # if ...
        # if not np.isclose(new_click, old_click, atol=0.000000001).all():
        #     handle_click_update(self, new_click[0], new_click[1])

    # def check_for_update(self, drawn_items):
    #     # drawn_items = self.widget.get_state()["draw_feature_collection_all"]
    #     prev_drawn_items = self.get_prev_drawn_items()
    #     if str(drawn_items) != str(prev_drawn_items):
    #         self.set_prev_drawn_items(drawn_items)
    #         # the drawn content on the map was updated. This means different selectables might have
    #         # been selected, so we should update the filterables based on the new selections.
    #         return True
    #     return False
    # 
    # def update_selections(self, marimo_widget) -> tuple[dict, dict]:
    #     drawn_items = marimo_widget.get_state()["draw_feature_collection_all"]
    #     needs_update = self.check_for_update(drawn_items)
    #     # print(drawn_items)
    #     if needs_update:
    #         print("drawn items updated")
    # 
    #     return self.current_selections, self.current_filtered_data
