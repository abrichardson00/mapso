import time
import traceback
from collections.abc import Callable
from typing import Any

from mapso.logs import LOGGER
from mapso.map import Map

# selection_output's kinds: the get_selection modes, plus the two older names
_KIND_ALIASES = {"bounds": "viewport", "polygon": "polygons"}
_KINDS = ("viewport", "polygons", "selected_polygons", "click")


class JupyterMap(Map):
    """
    A map for Jupyter (JupyterLab, Notebook 7, VS Code): the map IS displayable, and
    selections come back as callbacks or as outputs that refresh themselves.

        m = JupyterMap()
        m.add_data("ports", path, selected_by=["bounds", "polygon", "click"])
        m.add_circle_layer("ports")
        m                                          # the map (or display(m))

        m.selection_output("ports", "viewport")    # a table that follows the map
        m.on_selection("ports", lambda rel: print(rel.count("*").fetchone()[0]))
        m.layout()                                 # the map with its controls beside it

    Like ``MarimoMap``, the widget exists from the start (Python owns its state and every
    view asks for it when it mounts), so sources and layers can be added before or after
    the map is shown, and it can be shown any number of times. ``theme`` defaults to
    "auto": each view picks the light or dark basemap from JupyterLab's theme.

    Jupyter re-runs nothing on its own: code that should follow the map is registered as
    a callback (``on_selection``, ``on_update``, ``on_filter_change``) and runs in the
    kernel on each interaction. The controls (``controls()``, ``layer_control()``,
    ``selection_mode_control()``) are ordinary ipywidgets.
    """

    def __init__(self, globe: bool = True, theme="auto", **kwargs):
        # the same options as Map (height, bounds, render, map_options, ...)
        super().__init__(globe=globe, theme=theme, **kwargs)
        self._filter_version = 0
        self.on_filter_change(self._bump_filter_version)
        self._create_maplibre_shell()  # empty widget: projection, controls, draw
        self.m.observe(self.handle_update, names=self.OBSERVED_TRAITS)

    def _bump_filter_version(self, *_):
        self._filter_version += 1

    # ---- the widget --------------------------------------------------------------------

    def add_layer(self, source_name, layer_type, layer_name=None, properties=None,
                  maplibre_filter=None, tooltip=True):
        # the widget is live from the start: push a new layer straight to it (a re-add of
        # an existing layer is a no-op, so a re-run cell queues no duplicate)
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

    def show(self):
        """The map's widget (``mapso.widget.MapWidget``) - the same one every time."""
        return self.m

    def _repr_mimebundle_(self, **kwargs):
        # a bare `m` at the end of a cell displays the map
        return self.m._repr_mimebundle_(**kwargs)

    # ---- selections --------------------------------------------------------------------

    def on_selection(self, source_name: str, callback: Callable[[Any], None],
                     mode: Any = None, full_resolution: bool = True,
                     run_now: bool = True) -> Callable[[], None]:
        """
        Call ``callback(relation)`` with ``get_selection(source_name, mode,
        full_resolution)`` - a lazy DuckDB relation; ``.pl()``/``.df()`` it - whenever
        that selection changes: the viewport moves ('viewport'), a polygon is drawn,
        edited or deleted ('polygons'), the map is clicked ('click'), or a filter
        changes. Interactions that cannot change it (a pan, for a polygon selection)
        don't call it.

        ``mode`` is a mode name, None (the source's first mode), or a
        ``selection_mode_control()``: then the callback follows the control, and also
        runs when the reader switches mode. ``run_now`` calls it once straight away.
        Returns a function that unregisters the callback.

        An error in the callback is printed (stderr, like any widget callback's: where
        it shows depends on the frontend), not raised into the map's event handling.
        """
        self.selection_scope(source_name, _mode_value(mode))  # a bad mode fails here
        last = [object()]

        def fire(*_):
            current = _mode_value(mode)
            key = self._selection_key(source_name, current)
            if key == last[0]:
                return
            last[0] = key
            try:
                callback(self.get_selection(source_name, current, full_resolution))
            except Exception:
                traceback.print_exc()

        self._update_callbacks.append(fire)
        self._filter_listeners.append(fire)
        if hasattr(mode, "observe"):
            mode.observe(fire, names="value")
        if run_now:
            fire()
        else:  # from now on: only a change calls it
            last[0] = self._selection_key(source_name, _mode_value(mode))

        def remove():
            for registry in (self._update_callbacks, self._filter_listeners):
                if fire in registry:
                    registry.remove(fire)
            if hasattr(mode, "unobserve"):
                mode.unobserve(fire, names="value")
        return remove

    def _selection_key(self, source_name: str, mode: str | None):
        """What a selection depends on: when this is unchanged, so is the selection."""
        mode = self.selection_scope(source_name, mode)
        if mode == "polygons":
            state = tuple(sorted(self.drawn_polygons.items()))
        elif mode == "click":
            click = self.new_click
            state = None if click is None else (float(click[0]), float(click[1]), self.click_zoom)
        else:
            state = (self.bounds_wkt, self.current_zoom)
        return mode, state, self._filter_version

    def selection_output(self, source_name: str, kind: Any = "polygons",
                         full_resolution: bool = True, max_rows: int = 10,
                         render: Callable[[Any], Any] | None = None):
        """
        An ``ipywidgets.Output`` showing a source's selection, refreshed whenever it
        changes (see ``on_selection``). ``kind``:

        - 'viewport' (or 'bounds'): the features in view
        - 'polygons': inside any drawn polygon
        - 'selected_polygons': inside the drawn polygons that are selected
        - 'click': at the last click
        - a ``selection_mode_control()``: whichever of those the reader picked

        By default it shows the row count and the first ``max_rows`` rows.
        ``render(relation)`` replaces that with whatever it returns (displayed with
        IPython's ``display``), e.g. a summary frame or a chart. ``full_resolution``
        (default True) selects the raw features; False the current zoom's aggregates.

        Re-running the cell returns the SAME output (keyed by the arguments and the
        render function's name), redrawn with the new ``render``, so callbacks don't
        pile up one per run. Two outputs of one kind need differently named functions.
        """
        from IPython.display import clear_output, display
        from ipywidgets import Output

        if isinstance(kind, str):
            kind = _KIND_ALIASES.get(kind, kind)
            if kind not in _KINDS:
                raise ValueError(f"unknown selection kind {kind!r}; expected one of {_KINDS}")

        # re-running the cell returns the same output, with the new render: callbacks are
        # not stacked up, one per run, each re-querying on every pan
        key = (source_name, kind if isinstance(kind, str) else id(kind), full_resolution,
               max_rows, getattr(render, "__qualname__", None))
        outputs = self.__dict__.setdefault("_selection_outputs", {})
        if key in outputs:
            out, state = outputs[key]
            state["render"] = render
            state["refresh"](force=True)
            return out

        out = Output()
        state = {"render": render}

        def show(select):
            with out:  # an error shows here, where the table would have been
                clear_output(wait=True)
                try:
                    relation, render_ = select(), state["render"]
                    display(render_(relation) if render_ is not None
                            else _summary(relation, max_rows))
                except Exception:
                    traceback.print_exc()

        last = [object()]

        def refresh(*_, force=False):
            if kind == "selected_polygons":
                current = ("selected", tuple(sorted(self.selected_polygon_ids)),
                           self._selection_key(source_name, "polygons"))
            else:
                current = self._selection_key(source_name, _mode_value(kind))
            if force or current != last[0]:
                last[0] = current
                if kind == "selected_polygons":
                    show(lambda: self.get_data_in_selected_polygons(source_name, full_resolution))
                else:
                    show(lambda: self.get_selection(source_name, _mode_value(kind),
                                                    full_resolution))

        self.selection_scope(source_name, "polygons" if kind == "selected_polygons"
                             else _mode_value(kind))  # a mode the source lacks fails here
        self._update_callbacks.append(refresh)
        self._filter_listeners.append(refresh)
        if hasattr(kind, "observe"):
            kind.observe(refresh, names="value")
        state["refresh"] = refresh
        outputs[key] = (out, state)
        refresh()
        return out

    # ---- layout ------------------------------------------------------------------------

    def layout(self, sidebar: list | None = None, below: list | tuple = (),
               sidebar_width: str = "340px"):
        """
        The map and its controls laid out together, as one ipywidgets box: the map on the
        left, ``sidebar`` (default: every filter control, then the layer control) in a
        column on its right, and ``below`` (e.g. ``selection_output``s) under both.
        """
        from ipywidgets import HBox, Layout, VBox

        if sidebar is None:
            sidebar = [*self.controls().values(), self.layer_control()]
        # the map takes the width the sidebar leaves (min_width 0 lets it shrink: the map
        # is created once its container has a real size, and follows every resize)
        self.m.layout.flex = "1 1 0%"
        self.m.layout.min_width = "0"
        row = HBox([self.m, VBox(list(sidebar), layout=Layout(
            width=sidebar_width, flex="0 0 auto", overflow="auto", grid_gap="12px"))],
            layout=Layout(width="100%", align_items="flex-start", grid_gap="12px"))
        return VBox([row, *below], layout=Layout(width="100%")) if below else row


def _mode_value(mode):
    """A mode name from a name, None, or a selection-mode control."""
    value = getattr(mode, "value", mode)
    return _KIND_ALIASES.get(value, value) if isinstance(value, str) else value


def _summary(relation, max_rows: int):
    """The default selection view: the row count, then the first rows."""
    n = relation.aggregate("count(*)").fetchone()[0]
    head = relation.limit(max_rows).pl()
    head = head.drop([c for c in ("geom", "centroid") if c in head.columns])

    class _View:
        def _repr_html_(self):
            more = f" (first {max_rows} shown)" if n > max_rows else ""
            return f"<div><b>{n:,} rows</b>{more}</div>" + (head._repr_html_() if n else "")

        def __repr__(self):
            return f"{n:,} rows\n{head!r}"

    return _View()
