import time
from contextlib import contextmanager
from typing import Literal

import marimo as mo

from mapso.logs import LOGGER
from mapso.map import Map
from mapso.map.sources import ParquetSource


def _n_features(geojson_source) -> int:
    """Feature count of a maplibre GeoJSONSource's data dict (-1 if not a dict)."""
    data = getattr(geojson_source, "data", None)
    if isinstance(data, dict):
        return len(data.get("features", []))
    return -1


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

    def __init__(self, globe: bool = True,
                 # same Literal as Map.__init__; kept in sync by
                 # test_theme_literal_stays_in_sync_with_maplibre_basemaps
                 theme: Literal[
                     "dark-matter", "dark-matter-nolabels",
                     "positron", "positron-nolabels",
                     "voyager", "voyager-nolabels",
                     "liberty", "bright",
                 ] | None = None,
                 height: int = 500, render_buffer_fraction: float = 0.2,
                 zoom_hysteresis: float = 1.0):
        if theme is None:
            # follow the notebook theme; app_meta() can be absent outside a running
            # marimo app, so fall back to dark rather than failing.
            try:
                theme = mo.app_meta().theme or "dark"
            except Exception:
                theme = "dark"

        Map.__init__(self, globe=globe, theme=theme, height=height,
                     render_buffer_fraction=render_buffer_fraction,
                     zoom_hysteresis=zoom_hysteresis)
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
                t = time.perf_counter()
                self.m.add_source(source.name, source.maplibre_source)
                LOGGER.info("map: add_source %s %.3fs (%d features)", source.name,
                            time.perf_counter() - t, _n_features(source.maplibre_source))
                t = time.perf_counter()
                self.m.add_source(source.centroid_name, source.maplibre_centroid_source)
                LOGGER.info("map: add_source %s (centroid) %.3fs", source.centroid_name,
                            time.perf_counter() - t)

    def add_layer(self, source_name, layer_type, layer_name=None, properties=None,
                  maplibre_filter=None, tooltip=True):
        # if the layer already exists, super() is a no-op - skip the widget push too, so a
        # re-run doesn't queue a duplicate maplibre layer under the same id.
        existed = (self._resolve_layer_name(source_name, layer_type, layer_name)
                   in self.layers.get(source_name, {}))
        layer = super().add_layer(source_name, layer_type, layer_name,
                                  properties=properties, maplibre_filter=maplibre_filter,
                                  tooltip=tooltip)
        if not existed:
            with self._buffered_calls():
                t = time.perf_counter()
                self.m.add_layer(layer.to_maplibre())
                self._apply_layer_tooltip(layer)
                LOGGER.info("map: add_layer %s %.3fs", layer.name, time.perf_counter() - t)
        return layer

    def _mime_(self):
        # match the proven show() flow: mark rendered at display time (py-maplibre doesn't
        # reliably set it itself). Sources/layers are already in the synced `calls` trait.
        t = time.perf_counter()
        self.m._rendered = True
        result = super()._mime_()  # -> mo.ui.anywidget._mime_ (Map has no _mime_)
        LOGGER.info("map: display (_mime_) %.3fs (widget state serialization)",
                    time.perf_counter() - t)
        return result

    def debug_summary(self):
        """Like Map.debug_summary, but wrapped in mo.plain_text() so a bare
        ``m.debug_summary()`` cell renders as monospaced plain text."""
        return mo.plain_text(super().debug_summary())

    def show(self):
        """Back-compat: `m` is already the reactive widget, so this just returns `m`."""
        return self
