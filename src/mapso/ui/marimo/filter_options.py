"""
marimo filter controls: the map's synced control widgets (``Map.controls()``) wrapped as
reactive ``mo.ui.anywidget`` elements, plus ``synced_select`` for a one-of-many choice
that must look the same in every view.

Why not ``mo.ui.altair_chart`` / ``mo.ui.dropdown``: marimo keeps an input element's
value in the browser that set it. The kernel stores it, but never sends it to the OTHER
open views (a second tab, a marimo-studio view), so a brush dragged in one view filtered
the map everywhere while the other views' charts showed no brush. The controls here keep
their value in Python (the map's filter) and push it to every view - see
``mapso.widget.controls`` and ``mapso.map.controls``.

Reactivity: the wrapped elements are ``mo.ui.anywidget``, so a cell that references one
re-runs when it changes in ANY view. ``filters_changed`` (a ``mo.state`` getter) is for
cells that depend only on the map: call it (``filters_changed()``) in a cell whose output
should refresh when a filter changes, e.g. one computing ``m.get_data_in_bounds(...)``.
"""

from __future__ import annotations

from typing import Any

import marimo as mo
from marimo._runtime.context import ContextNotInitializedError, get_context

from mapso.map import Map
from mapso.widget.controls import SelectControl, SyncedControl


class SyncedElement(mo.ui.anywidget):
    """A ``mo.ui.anywidget`` around a synced control whose ``.value`` is the control's
    value (the brushed range in wire units, the selected categories, the chosen option)
    rather than the whole trait dict. Setting it from Python updates every view."""

    @property
    def value(self) -> Any:
        return self.widget.current_value


def current_cell_id():
    """The id of the marimo cell running right now, or None outside a cell."""
    try:
        return get_context().cell_id
    except ContextNotInitializedError:
        return None


def bind_widget_to_cell(widget: SyncedControl, cell_id) -> None:
    """
    Make a widget's comm (and the virtual file serving its JS) live as long as
    ``cell_id``'s output instead of the cell that is running now.

    marimo registers a widget's comm, and the virtual file it mints for the widget's ESM,
    as lifecycle items of the cell that CREATED the widget, and disposes them (a
    ModelClose to every view, the file unserved) when that cell re-runs. A control is
    created by whichever cell first asks the map for it - typically one that references
    the map and so re-runs on every pan - while the widget itself lives on, held by the
    map. Its model would be closed under it on the first map move and every view would
    then report "Model not found" (and a fresh page could no longer fetch the JS). The
    control belongs to the map, so those items are moved to the map's cell: they are
    disposed when the map is rebuilt, like the map widget's own. With no cell to move
    them to they are dropped, and the comm lives with the widget.

    This reaches into marimo's cell lifecycle registry (there is no public way to hand a
    resource to another cell); every lookup is defensive, and ensure_widget_open() is
    the fallback if a comm gets closed regardless.
    """
    try:
        ctx = get_context()
    except ContextNotInitializedError:
        return
    comm = getattr(widget, "comm", None)
    current = ctx.cell_id
    if comm is None or current is None or current == cell_id:
        return
    esm_url = getattr(getattr(comm, "esm_spec", None), "url", None)
    try:
        registry = ctx.cell_lifecycle_registry
        items = registry.registry.get(current, ())
    except AttributeError:
        return
    for item in list(items):
        is_comm = getattr(item, "_comm", None) is comm
        vfile = getattr(item, "_virtual_file", None)
        is_esm = esm_url is not None and getattr(vfile, "url", None) == esm_url
        if is_comm or is_esm:
            items.discard(item)
            if cell_id is not None:
                registry.inject(cell_id, item)


def ensure_widget_open(widget: SyncedControl) -> None:
    """Re-open a control's comm (same model id, so existing outputs still address it) if
    marimo closed it - a view that renders it next gets a fresh ModelOpen."""
    comm = getattr(widget, "comm", None)
    if comm is None or not getattr(comm, "_closed", False):
        return
    from marimo._plugins.ui._impl.anywidget.init import init_marimo_widget

    init_marimo_widget(widget)


def synced_element(map: Map, key, widget: SyncedControl) -> SyncedElement:
    """The one marimo element for a control (cached on the map). Wrapping a widget twice
    would give two elements sharing one comm, and only the last one's cells would
    re-run on a change - so a widget is wrapped exactly once, and its comm is re-homed
    to the map's cell (see bind_widget_to_cell)."""
    cache = map.__dict__.setdefault("_marimo_controls", {})
    element = cache.get(key)
    if element is None or element.widget is not widget:
        element = cache[key] = SyncedElement(widget)
    else:
        ensure_widget_open(widget)
    bind_widget_to_cell(widget, map.__dict__.get("_home_cell_id"))
    return element


def filters_changed(map: Map):
    """A marimo state getter that ticks on every filter change of ``map`` (from a control
    in any view, or from code). Created once per map."""
    state = map.__dict__.get("_filters_changed_state")
    if state is None:
        get_changed, set_changed = mo.state(0)
        map.on_filter_change(lambda *_: set_changed(lambda v: v + 1))
        state = map.__dict__["_filters_changed_state"] = (get_changed, set_changed)
    return state[0]


def filter_controls(map: Map, source_name: str | None = None):
    """
    One synced control per filter on a map, without any layout around them. Returns
    ``(controls, filters_changed)``:

    - ``controls`` maps ``(source_name, column)`` to a reactive element (a brushable
      histogram for a range filter, a clickable category list for a multi-select). Display
      one directly - its own cell, a layout, a Studio view. Brushing or clicking it filters
      the map, and the brush shows in EVERY view of the notebook. A cell that references
      the element re-runs on every change.
    - ``filters_changed`` is a marimo state getter for cells that reference only the map.
      Call it (``filters_changed()``) in a cell whose output should refresh when a filter
      changes:

          controls, filters_changed = filter_controls(m)
          time_filter = controls[("events", "timestamp")]
          ...
          filters_changed()                 # <- re-run this cell on any filter change
          m.get_data_in_polygons("events")  # ...so the selection tracks the filters

    Controls are built once per filter (``Map.controls``) and start from the filter's
    current state, so re-running the calling cell keeps the brush.
    """
    controls = {key: synced_element(map, key, widget)
                for key, widget in Map.controls(map, source_name).items()}
    return controls, filters_changed(map)


def filter_options(map: Map):
    """
    The filter controls for a map as one panel. Returns ``(panel, filters_changed)``:

    - ``panel`` is an ``mo.accordion`` of the controls from :func:`filter_controls` -
      display it directly (e.g. ``mo.hstack([panel, m])``).
    - ``filters_changed`` is the same state getter :func:`filter_controls` returns.
    """
    controls, get_changed = filter_controls(map)
    panels = {f"{source_name} · {column}": control for (source_name, column), control in controls.items()}
    return mo.accordion(panels), get_changed


def synced_select(options, value: Any = None, label: str = "") -> SyncedElement:
    """
    A one-of-many choice whose value lives in the kernel and shows the same in every view
    (a ``mo.ui.dropdown`` changed in one view keeps its old value in the others).

    ``options``: a ``{label: value}`` dict, or a list of values. ``value`` defaults to the
    first option. The element's ``.value`` is the chosen value; a cell referencing the
    element re-runs when it changes in any view, and ``element.value = v`` from Python
    updates every view.
    """
    return SyncedElement(SelectControl(options, value=value, label=label))
