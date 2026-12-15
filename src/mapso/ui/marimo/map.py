import time
from typing import Literal

import marimo as mo

from mapso.logs import LOGGER
from mapso.map import Map
from mapso.ui.marimo.filter_options import (
    SyncedElement,
    current_cell_id,
    filters_changed,
    selection_state,
    synced_element,
)


class MarimoMap(Map, mo.ui.anywidget):
    """
    A map that IS a reactive marimo UI element.

    MarimoMap subclasses ``mo.ui.anywidget`` and wraps its own underlying maplibre widget,
    so the ``m`` object is the single thing you both display and reference in the notebook:

        from mapso.marimo import Map
        m = Map()
        m.add_data("pts", df, selected_by=["polygon", "bounds"])
        m.add_layer("pts", "circle")
        m                                  # renders the map

        m.get_data_in_polygons("pts")      # re-runs on every pan/zoom/draw

    Because ``m`` is a reactive UI element, a cell that calls one of its selection getters
    references ``m`` and so re-runs automatically on map interaction - no ``show()`` handle
    and no bare ``widget`` line. Filters have their own synced controls (``m.controls()``,
    reactive elements that look the same in every view) and a change signal
    (``m.filters_changed``) for cells that reference only the map.

    Sources/layers are added to the underlying widget as add_data/add_layer are called.
    The widget (mapso.widget.MapWidget) keeps them as Python-side state that every view
    fetches when it mounts, so the order of add/display doesn't matter, and the map also
    works where it is displayed late or more than once (e.g. marimo-studio views).
    """

    def __init__(self, globe: bool = True,
                 # same Literal as Map.__init__; kept in sync by
                 # test_theme_literal_stays_in_sync_with_maplibre_basemaps
                 theme: Literal[
                     "dark-matter", "dark-matter-nolabels",
                     "positron", "positron-nolabels",
                     "voyager", "voyager-nolabels",
                     "liberty", "bright",
                     "auto",
                 ] | tuple[str, str] | None = "auto",
                 height: int = 500, render_buffer_fraction: float = 0.2,
                 zoom_hysteresis: float = 1.0,
                 bounds: tuple[float, float, float, float] | None = None,
                 memory_limit: str | float | None = None,
                 render: Literal["geojson", "mvt"] | None = None,
                 map_options: dict | None = None,
                 tooltip_style: dict | str | None = None,
                 draw: bool = True):
        if theme is None:
            # "auto" follows the page's scheme LIVE in every view (the notebook's theme, a
            # Studio view's toggle); this was app_meta().theme, fixed when the map was made
            theme = "auto"

        Map.__init__(self, globe=globe, theme=theme, height=height,
                     render_buffer_fraction=render_buffer_fraction,
                     zoom_hysteresis=zoom_hysteresis, bounds=bounds,
                     memory_limit=memory_limit, render=render, map_options=map_options,
                     tooltip_style=tooltip_style, draw=draw)
        # the cell this map is built in: its synced controls' comms are bound to it (they
        # are created later, from whichever cell first asks for them - see
        # filter_options.bind_widget_to_cell)
        self._home_cell_id = current_cell_id()
        self._create_maplibre_shell()           # empty widget: projection, controls, draw
        mo.ui.anywidget.__init__(self, self.m)  # wrap it as the marimo element (sets self.widget = self.m)
        self.m.observe(self._handle_update, names=self._OBSERVED_TRAITS)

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
            t = time.perf_counter()
            self._ensure_widget_tile_source(source_name)
            self.m.add_layer(layer.to_maplibre())
            self._apply_layer_tooltip(layer)
            LOGGER.info("map: add_layer %s %.3fs", layer.name, time.perf_counter() - t)
        return layer

    def controls(self, source_name: str | None = None) -> dict[tuple[str, str], SyncedElement]:
        """
        One reactive, synced control per filter, keyed by ``(source_name, column)`` - see
        ``Map.controls``. Each is a ``mo.ui.anywidget`` whose state is the map's filter:
        brushing it in any view (the notebook, a second tab, a marimo-studio view) filters
        the map and moves the brush everywhere, and a cell that references it re-runs on
        every change. Built once per filter, so re-running the cell keeps the brush.
        """
        return {key: synced_element(self, key, widget)
                for key, widget in Map.controls(self, source_name).items()}

    def layer_control(self, layout: str | None = None) -> SyncedElement:
        """The map's layer control (``Map.layer_control``) as a reactive marimo element:
        restyle the layers from any view, and every view of the map and of the control
        follows. ``.value`` is the layers' current style. ``layout``: "dropdown" (a layer
        picker; the default) or "list" (every layer stacked)."""
        return synced_element(self, "__layers__", Map.layer_control(self, layout))

    def selection_mode_control(self, source_name: str, value: str | None = None,
                               label: str = "Selection") -> SyncedElement:
        """``Map.selection_mode_control`` as a reactive marimo element: a cell that
        references it re-runs when the mode changes in any view, and its ``.value`` goes
        straight to ``m.get_selection(source_name, mode.value)``."""
        return synced_element(self, ("__selection_mode__", source_name),
                              Map.selection_mode_control(self, source_name, value, label))

    @property
    def filters_changed(self):
        """A marimo state getter that ticks on every filter change, for a cell that
        references only ``m`` but should re-run when a filter changes - e.g. one computing
        ``m.get_data_in_bounds(...)``. marimo tracks state by GLOBAL NAME, so bind it in the
        map's cell (``filters_changed = m.filters_changed``) and call ``filters_changed()``
        in the other cell; ``m.filters_changed()`` there is not seen."""
        return filters_changed(self)

    def selection_state(self, source_name: str, mode="latest", full_resolution: bool = True):
        """
        A marimo state getter holding ``source_name``'s selection: call it for a
        ``Selection(mode, data)`` - ``data`` is ``get_selection(source_name, mode,
        full_resolution)``, a lazy relation, and ``mode`` the mode it was read in (None
        when a "latest" selection has nothing selected). It is set only when the
        selection changes, so a cell that calls it re-runs on a new click or polygon, not
        on every pan - as long as the cell does not ALSO name ``m`` (any cell naming the
        map re-runs on every pan; write to dynamic layers through the handles
        ``add_dynamic_data`` returns). Bind it to a global name in the map's cell, as
        marimo tracks state by name::

            selection = m.selection_state("ships")          # the map's cell
            ...
            picked = selection()                            # another cell
            picked.data.limit(10).pl()

        ``mode``: "latest" (default: the click or the drawn polygons, whichever the reader
        used last), "click", "polygons", "viewport", or a selection_mode_control().
        """
        return selection_state(self, source_name, mode, full_resolution)

    def _mime_(self):
        t = time.perf_counter()
        result = super()._mime_()  # -> mo.ui.anywidget._mime_ (Map has no _mime_)
        LOGGER.info("map: display (_mime_) %.3fs (widget state serialization)",
                    time.perf_counter() - t)
        return result

    def _debug_summary(self):
        """Like Map._debug_summary, but wrapped in mo.plain_text() so a bare
        ``m._debug_summary()`` cell renders as monospaced plain text."""
        return mo.plain_text(super()._debug_summary())

    def show(self):
        """Back-compat: `m` is already the reactive widget, so this just returns `m`."""
        return self
