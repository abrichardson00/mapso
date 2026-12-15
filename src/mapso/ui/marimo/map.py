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

    ``m`` is the one thing you both display and reference in the notebook:

        from mapso.marimo import Map
        m = Map()
        m.add_data("pts", df, selected_by=["polygon", "bounds"])
        m.add_layer("pts", "circle")
        m                                  # renders the map

        m.get_data_in_polygons("pts")      # re-runs on every pan/zoom/draw

    A cell that calls one of its selection getters references ``m``, so it re-runs on map
    interaction. Filters have synced controls (``m.controls()``) and a change signal
    (``m.filters_changed``) for cells that reference only the map. Sources and layers can
    be added before or after the map is displayed, and it can be displayed more than once.
    """

    def __init__(self, globe: bool = True,
                 # same Literal as Map.__init__ (checked by a test)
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
            # "auto": each view follows its page's light/dark scheme
            theme = "auto"

        Map.__init__(self, globe=globe, theme=theme, height=height,
                     render_buffer_fraction=render_buffer_fraction,
                     zoom_hysteresis=zoom_hysteresis, bounds=bounds,
                     memory_limit=memory_limit, render=render, map_options=map_options,
                     tooltip_style=tooltip_style, draw=draw)
        # the synced controls' comms are bound to this cell (bind_widget_to_cell)
        self._home_cell_id = current_cell_id()
        self._create_maplibre_shell()           # empty widget: projection, controls, draw
        mo.ui.anywidget.__init__(self, self.m)  # sets self.widget = self.m
        self.m.observe(self._handle_update, names=self._OBSERVED_TRAITS)

    def add_layer(self, source_name, layer_type, layer_name=None, properties=None,
                  maplibre_filter=None, tooltip=True):
        # a re-add is a no-op: skip the widget push too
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
        One reactive, synced control per filter, keyed by ``(source_name, column)``.

        Each is a ``mo.ui.anywidget`` whose state is the map's filter: brushing it in any
        view filters the map and moves the brush everywhere, and a cell that references it
        re-runs on every change. See ``Map.controls``.
        """
        return {key: synced_element(self, key, widget)
                for key, widget in Map.controls(self, source_name).items()}

    def layer_control(self, layout: str | None = None) -> SyncedElement:
        """The map's layer control (``Map.layer_control``) as a reactive marimo element.

        ``.value`` is the layers' current style. ``layout``: "dropdown" (a layer picker; the
        default) or "list" (every layer stacked).
        """
        return synced_element(self, "__layers__", Map.layer_control(self, layout))

    def selection_mode_control(self, source_name: str, value: str | None = None,
                               label: str = "Selection") -> SyncedElement:
        """``Map.selection_mode_control`` as a reactive marimo element.

        Pass its ``.value`` to ``m.get_selection(source_name, mode.value)``.
        """
        return synced_element(self, ("__selection_mode__", source_name),
                              Map.selection_mode_control(self, source_name, value, label))

    @property
    def filters_changed(self):
        """A marimo state getter that ticks on every filter change.

        marimo tracks state by global name, so bind it in the map's cell
        (``filters_changed = m.filters_changed``) and call ``filters_changed()`` in the
        cell that should re-run; ``m.filters_changed()`` there is not seen.
        """
        return filters_changed(self)

    def selection_state(self, source_name: str, mode="latest", full_resolution: bool = True):
        """
        A marimo state getter holding ``source_name``'s selection.

        Calling it returns ``Selection(mode, data)``: ``data`` is ``get_selection(source_name,
        mode, full_resolution)``, a lazy relation, and ``mode`` the mode it was read in (None
        when a "latest" selection has nothing selected). It changes only with the selection,
        so a cell that calls it re-runs on a new click or polygon, not on every pan, as long
        as the cell does not also name ``m``. Bind it to a global name in the map's cell::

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
        """Map._debug_summary as mo.plain_text()."""
        return mo.plain_text(super()._debug_summary())

    def show(self):
        """Returns `m`, which is already the reactive widget."""
        return self
