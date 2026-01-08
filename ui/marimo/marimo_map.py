


import marimo as mo
import numpy as np
from map.helpers import maplibre_bounds_to_wkt
from map.map import Map
from time import sleep

class MarimoMap(Map):
    """
    A map widget
    """

    def __init__(self):
        super().__init__()

        self.widget = None

    def show(self):

        # with mo.capture_stderr() as buffer:
        #   print(buffer.getvalue())
        # self.m = None
        # mo.output.replace(self.widget)
        # mo.output.clear()
        # print('yo')
        

        self.create_maplibre_map()

        # sleep(2.0)
        self.widget = mo.ui.anywidget(self.m)
        self.widget.observe(self.handle_update, names=["view_state", "clicked"])
        
        # self.m._use_message_queue = True
        # self.m._on_rendered('yo')

        return self.widget
    
    def handle_update(self, widget_state):
        """
        Gets called automatically by the widget via 
        self.widget.observe(self.handle_update, names=['view_state'])
        """
        if widget_state["type"] == "change" and widget_state["name"] == "view_state":
            new_bounds_wkt = maplibre_bounds_to_wkt(widget_state["new"]["bounds"])

            old_bounds_wkt = ""
            if "old" in widget_state:
                if len(widget_state["old"]) > 0:
                    old_bounds_wkt = maplibre_bounds_to_wkt(widget_state["old"]["bounds"])

            if new_bounds_wkt != old_bounds_wkt:
                self.update_data_in_bounds(new_bounds_wkt, widget_state['new']['zoom'])

        if widget_state["type"] == "change" and widget_state["name"] == "clicked":
            new_click = np.array([widget_state["new"]["lng"], widget_state["new"]["lat"]])

            old_click = np.array([181, 91])
            if "old" in widget_state:
                if len(widget_state["old"]) > 0:
                    old_click = np.array([widget_state["old"]["lng"], widget_state["old"]["lat"]])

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
