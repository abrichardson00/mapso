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

from datetime import date
from typing import Any

import marimo as mo
from marimo._runtime.context import ContextNotInitializedError, get_context

from mapso.map import Map
from mapso.map.controls import from_wire, to_wire
from mapso.widget.controls import RangeControl, SelectControl, SyncedControl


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


def selection_state(map: Map, source_name: str, mode: Any = "latest",
                    full_resolution: bool = True):
    """A marimo state getter whose value is ``source_name``'s selection, a
    ``Selection(mode, data)``, set each time it changes (``Map.on_selection``). Created
    once per (source, mode, full_resolution)."""
    from mapso.map.mixins.selection import Selection

    # a SyncedElement (MarimoMap.selection_mode_control) follows its widget
    mode = mode.widget if isinstance(mode, SyncedElement) else mode
    cache = map.__dict__.setdefault("_selection_states", {})
    key = (source_name, mode if isinstance(mode, str) or mode is None else id(mode),
           full_resolution)
    if key not in cache:
        get_selection, set_selection = mo.state(
            map._current_selection(source_name, mode, full_resolution))
        map.on_selection(
            source_name,
            lambda data: set_selection(
                Selection(map._resolve_selection_mode(source_name, mode), data)),
            mode=mode, full_resolution=full_resolution, run_now=False)
        cache[key] = get_selection
    return cache[key]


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


class SyncedRange(SyncedElement):
    """The element :func:`synced_range` returns. ``.value`` is the brushed ``(lo, hi)`` in
    the axis' own units (datetimes on a time axis), or the whole axis when there is no
    brush; ``set_bars`` redraws the histogram under the brush."""

    @property
    def value(self) -> tuple:
        widget = self.widget
        wire = widget.selection or widget.domain
        return tuple(from_wire(v, widget._like) for v in wire)

    @value.setter
    def value(self, value) -> None:
        widget = self.widget
        is_time = widget.kind == "time"
        widget.set_value(None if value is None else [to_wire(v, is_time) for v in value])

    @property
    def brushed(self) -> bool:
        """Whether a brush is drawn (``.value`` is the whole axis when not)."""
        return self.widget.selection is not None

    def set_bars(self, counts, current=None, label: str | None = None) -> None:
        """New bar heights, one per bin of the axis the element was made with (the axis
        and the brush stay). ``current``, if given, is drawn over them on the same scale,
        like a crossfilter count; ``label`` replaces the label."""
        widget = self.widget
        with widget.hold_sync():
            widget.bins = {**widget.bins, "count": [float(c) for c in counts]}
            widget.current = (None if current is None else
                              {"x": widget.bins["x"], "count": [float(c) for c in current]})
            if label is not None:
                widget.label = label


def synced_range(x, counts, *, width=None, value=None, label: str = "",
                 height: int = 64, snap: bool = False) -> SyncedRange:
    """
    A brushable histogram whose brush lives in the kernel and shows the same in every
    view - :func:`synced_select`'s counterpart for a range that is not a map filter (a
    time window over data you query yourself, say).

    ``x`` are the bin starts (numbers, or datetimes/dates for a time axis, which then
    labels its ticks with dates and times), ``counts`` the bar heights, ``width`` the bin
    width in ``x``'s units (a ``timedelta`` on a time axis; default: the spacing of
    ``x``). ``value`` is an initial ``(lo, hi)``. The element's ``.value`` is ``(lo, hi)``
    in ``x``'s units - the whole axis while nothing is brushed - and a cell referencing
    the element re-runs when the brush changes in any view. ``snap=True`` makes the
    brush's edges snap to the bins' edges as it is dragged (a window of whole hours over
    hourly bins, say).
    """
    x = list(x)
    if not x:
        raise ValueError("synced_range needs at least one bin")
    is_time = isinstance(x[0], date)
    xs = [to_wire(v, is_time) for v in x]
    if width is None:
        step = (xs[1] - xs[0]) if len(xs) > 1 else 1.0
    else:
        step = width.total_seconds() * 1000.0 if is_time else float(width)
    control = RangeControl(
        kind="time" if is_time else "number",
        domain=[xs[0], xs[-1] + step],
        bins={"x": xs, "count": [float(c) for c in counts], "width": step},
        label=label, height=height, snap=step if snap else None)
    control._like = x[0] if is_time else 0.0
    element = SyncedRange(control)
    if value is not None:
        element.value = value
    return element
