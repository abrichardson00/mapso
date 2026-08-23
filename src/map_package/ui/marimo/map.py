import marimo as mo
from map_package.map import Map


class MarimoMap(Map):
    """
    Map for marimo notebooks. Wraps the maplibre widget in mo.ui.anywidget so drawn
    selections update reactively, and follows the notebook's light/dark theme.
    """

    def __init__(self, theme: str = None):
        if theme is None:
            # follow the notebook theme; app_meta() can be absent outside a running
            # marimo app, so fall back to dark rather than failing.
            try:
                theme = mo.app_meta().theme or "dark"
            except Exception:
                theme = "dark"
        super().__init__(theme=theme)

    def show(self) -> "mo.ui.anywidget":
        """
        Build the map and return it as a marimo UI element. We observe the marimo
        wrapper (not the raw widget) so its reactive value tracks interactions.
        """
        self._create_maplibre_map()
        self.widget = mo.ui.anywidget(self.m)
        self.widget.observe(self.handle_update, names=self.OBSERVED_TRAITS)
        return self.widget
