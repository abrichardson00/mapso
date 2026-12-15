"""ShinyMap: a mapso map for Shiny for Python, shown through ``shinywidgets``, whose
interactions and filter changes are reactive values."""

from __future__ import annotations

import time
from typing import Any, Literal

from duckdb import DuckDBPyRelation
from shiny import reactive

from mapso.logs import LOGGER
from mapso.map import Map
from mapso.widget import MapWidget
from mapso.widget.controls import SelectControl


class ShinyMap(Map):
    """
    A mapso map whose interactions are Shiny reactive values.

        from shiny import App, render, ui
        from shinywidgets import output_widget, render_widget
        from mapso.ui.shiny import ShinyMap

        def server(input, output, session):
            m = Map(height=500)   # from mapso.shiny import Map
            m.add_data("quakes", "earthquakes.parquet", selected_by=["bounds", "polygon"])
            m.add_circle_layer("quakes", color_by="Depth")

            @render_widget
            def map():
                return m.widget

            @render.data_frame
            def table():
                return m.selection("quakes").limit(500).pl()   # re-runs on pan/zoom/draw

    Build the map, and its controls, inside the server function: shinywidgets ties a
    widget to the session that creates it, and closes one created by a render function
    when that re-runs. The widget exists from construction, so sources and layers can be
    added before or after it is shown.
    """

    def __init__(self, globe: bool = True,
                 theme: Literal[
                     "dark-matter", "dark-matter-nolabels",
                     "positron", "positron-nolabels",
                     "voyager", "voyager-nolabels",
                     "liberty", "bright",
                     "auto",
                 ] | tuple[str, str] | None = "auto",
                 height: int = 500, **kwargs: Any):
        Map.__init__(self, globe=globe, theme=theme, height=height, **kwargs)
        self._interactions = reactive.value(0)
        self._filter_ticks = reactive.value(0)
        self._create_maplibre_shell()  # sources/layers are pushed as added
        self.m.observe(self._handle_update, names=self._OBSERVED_TRAITS)
        #: the map's anywidget: return it from a ``@render_widget`` function
        self.widget: MapWidget = self.m
        # run inside a Shiny reactive effect, so readers are invalidated in the same flush
        self.on_update(lambda _m: self._tick(self._interactions))
        self.on_filter_change(lambda *_: self._tick(self._filter_ticks))

    @staticmethod
    def _tick(value: reactive.Value) -> None:
        with reactive.isolate():
            value.set(value.get() + 1)

    # ---- display ----------------------------------------------------------------------

    def show(self) -> MapWidget:
        """The widget, built at construction."""
        return self.m

    def add_layer(self, source_name, layer_type, layer_name=None, properties=None,
                  maplibre_filter=None, tooltip=True):
        # the widget exists, so a new layer goes straight to it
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

    # ---- reactivity -------------------------------------------------------------------

    def interactions(self) -> int:
        """A counter of map interactions (view change, click, polygon draw/edit/delete).

        Reading it in a reactive context re-runs that context on the next one."""
        return self._interactions()

    def filters_changed(self) -> int:
        """A counter of filter changes, from a control or from code.

        Reading it in a reactive context re-runs that context on the next one."""
        return self._filter_ticks()

    def changed(self) -> None:
        """Take a reactive dependency on every map interaction AND filter change."""
        self.interactions()
        self.filters_changed()

    def selection_mode(self, source_name: str) -> str:
        """The value of ``source_name``'s selection-mode control, read reactively."""
        from shinywidgets import reactive_read

        control = self.selection_mode_control(source_name)
        return reactive_read(control, "value")

    def selection(self, source_name: str, mode: str | SelectControl | None = None,
                  full_resolution: bool = True) -> DuckDBPyRelation:
        """
        ``Map.get_selection`` read reactively, as a lazy relation (``.pl()``/``.df()``).

        Re-runs the calling render function or ``@reactive.calc`` on every map
        interaction and filter change.

        :param mode: 'viewport', 'polygons', 'click', None for the source's first mode,
            or a selection-mode control whose value is read reactively.
        :param full_resolution: read the raw features (default) rather than the
            current zoom's aggregation.
        """
        self.changed()
        if isinstance(mode, SelectControl):
            from shinywidgets import reactive_read

            mode = reactive_read(mode, "value")
        return self.get_selection(source_name, mode, full_resolution=full_resolution)

    def selection_calc(self, source_name: str, mode: str | SelectControl | None = None,
                       full_resolution: bool = True):
        """``selection`` as a ``reactive.calc``, for outputs sharing one selection.

        Create it in the server function."""

        @reactive.calc
        def _selection() -> DuckDBPyRelation:
            return self.selection(source_name, mode, full_resolution=full_resolution)

        return _selection
