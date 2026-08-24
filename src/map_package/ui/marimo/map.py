from contextlib import contextmanager

import marimo as mo

from map_package.map import Map
from map_package.map.sources import ParquetSource


class MarimoMap(Map, mo.ui.anywidget):
    """
    A map that IS a reactive marimo UI element.

    MarimoMap subclasses ``mo.ui.anywidget`` and wraps its own underlying maplibre widget,
    so the ``m`` object is the single thing you both display and reference in the notebook:

        m = MarimoMap()
        m.add_data("pts", df, selected_by=["polygon", "bounds"])
        m.add_layer("pts", "circle")
        m                                  # renders the map

        m.get_data_in_polygons("pts")      # re-runs on every pan/zoom/draw

    Because ``m`` is a reactive UI element, a cell that calls one of its selection getters
    references ``m`` and so re-runs automatically on map interaction - no ``show()`` handle
    and no bare ``widget`` line. (Filters are a separate reactive signal; see filter_options.)

    Sources/layers are added to the underlying widget as add_data/add_layer are called;
    each add routes into the widget's synced ``calls`` trait (see _buffered_calls) so it is
    replayed when the frontend mounts - the same mechanism the old show() path relied on.
    """

    def __init__(self, theme: str = None):
        if theme is None:
            # follow the notebook theme; app_meta() can be absent outside a running
            # marimo app, so fall back to dark rather than failing.
            try:
                theme = mo.app_meta().theme or "dark"
            except Exception:
                theme = "dark"

        Map.__init__(self, theme=theme)
        self._create_maplibre_shell()           # empty widget: projection, controls, draw
        mo.ui.anywidget.__init__(self, self.m)  # wrap it as the marimo element (sets self.widget = self.m)
        self.m.observe(self.handle_update, names=self.OBSERVED_TRAITS)

    @contextmanager
    def _buffered_calls(self):
        """
        Route add_source/add_layer into the widget's synced ``calls`` trait rather than a
        one-shot self.send(). Wrapping the widget flips ``_rendered`` to True, which would
        otherwise send calls to a not-yet-mounted frontend (lost); with it False, add_call
        appends to ``calls``, which the frontend replays on mount.
        """
        prev = self.m._rendered
        self.m._rendered = False
        try:
            yield
        finally:
            self.m._rendered = prev

    def add_data(self, name, df, *args, **kwargs):
        super().add_data(name, df, *args, **kwargs)
        source = self.sources[name]
        if isinstance(source, ParquetSource):
            with self._buffered_calls():
                self.m.add_source(source.name, source.maplibre_source)
                self.m.add_source(source.centroid_name, source.maplibre_centroid_source)

    def add_layer(self, source_name, layer_type, layer_name=None, properties=None,
                  maplibre_filter=None, tooltip=True):
        layer = super().add_layer(source_name, layer_type, layer_name,
                                  properties=properties, maplibre_filter=maplibre_filter,
                                  tooltip=tooltip)
        with self._buffered_calls():
            self.m.add_layer(layer.to_maplibre())
            self._apply_layer_tooltip(layer)
        return layer

    def _mime_(self):
        # match the proven show() flow: mark rendered at display time (py-maplibre doesn't
        # reliably set it itself). Sources/layers are already in the synced `calls` trait.
        self.m._rendered = True
        return super()._mime_()  # -> mo.ui.anywidget._mime_ (Map has no _mime_)

    def show(self):
        """Back-compat: `m` is already the reactive widget, so this just returns `m`."""
        return self
