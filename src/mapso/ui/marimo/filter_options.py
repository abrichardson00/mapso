"""
marimo filter controls: the map's synced controls as reactive ``mo.ui.anywidget``
elements, plus ``synced_select`` and ``synced_range``.

Their values live in the kernel and show the same in every view, which marimo's own
input elements don't (each keeps its value in the browser that set it).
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
    """A ``mo.ui.anywidget`` around a synced control, whose ``.value`` is the control's value.

    That is the brushed range in wire units, the selected categories or the chosen
    option. Setting it from Python updates every view.
    """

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
    """Move a widget's comm and ESM file to ``cell_id``'s lifecycle (the map's cell).

    marimo disposes them when the cell that created the widget re-runs, which for a
    control is often a cell that re-runs on every pan ("Model not found" in every view).
    This reaches into marimo's private cell lifecycle registry.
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
    """Re-open a control's comm under the same model id if marimo closed it."""
    comm = getattr(widget, "comm", None)
    if comm is None or not getattr(comm, "_closed", False):
        return
    from marimo._plugins.ui._impl.anywidget.init import init_marimo_widget

    init_marimo_widget(widget)


def synced_element(map: Map, key, widget: SyncedControl) -> SyncedElement:
    """The one marimo element for a control, cached on the map.

    Two elements sharing one comm would only re-run the last one's cells.
    """
    cache = map.__dict__.setdefault("_marimo_controls", {})
    element = cache.get(key)
    if element is None or element.widget is not widget:
        element = cache[key] = SyncedElement(widget)
    else:
        ensure_widget_open(widget)
    bind_widget_to_cell(widget, map.__dict__.get("_home_cell_id"))
    return element


def filters_changed(map: Map):
    """A marimo state getter that ticks on every filter change of ``map``, from any view or code."""
    state = map.__dict__.get("_filters_changed_state")
    if state is None:
        get_changed, set_changed = mo.state(0)
        map.on_filter_change(lambda *_: set_changed(lambda v: v + 1))
        state = map.__dict__["_filters_changed_state"] = (get_changed, set_changed)
    return state[0]


def selection_state(map: Map, source_name: str, mode: Any = "latest",
                    full_resolution: bool = True):
    """A marimo state getter whose value is ``source_name``'s ``Selection(mode, data)``.

    Set each time the selection changes; created once per (source, mode, full_resolution).
    """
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
    """One synced control per filter on a map. Returns ``(controls, filters_changed)``.

    - ``controls`` maps ``(source_name, column)`` to a reactive element (a brushable
      histogram for a range filter, a category list for a multi-select). Using it filters
      the map in every view, and a cell that references it re-runs on every change.
    - ``filters_changed`` is a marimo state getter: call it in a cell that should re-run
      on any filter change:

          controls, filters_changed = filter_controls(m)
          ...
          filters_changed()                 # re-run this cell on any filter change
          m.get_data_in_polygons("events")

    Controls start from the filter's current state, so re-running the cell keeps the brush.
    """
    controls = {key: synced_element(map, key, widget)
                for key, widget in Map.controls(map, source_name).items()}
    return controls, filters_changed(map)


def filter_options(map: Map):
    """The filter controls for a map as one panel. Returns ``(panel, filters_changed)``.

    ``panel`` is an ``mo.accordion`` of the controls from :func:`filter_controls`
    (display it, e.g. ``mo.hstack([panel, m])``); ``filters_changed`` is as there.
    """
    controls, get_changed = filter_controls(map)
    panels = {f"{source_name} · {column}": control for (source_name, column), control in controls.items()}
    return mo.accordion(panels), get_changed


def synced_select(options, value: Any = None, label: str = "") -> SyncedElement:
    """A one-of-many choice whose value lives in the kernel and shows the same in every view.

    ``options``: a ``{label: value}`` dict, or a list of values. ``value`` defaults to the
    first option. The element's ``.value`` is the chosen value; a cell referencing it
    re-runs when it changes in any view, and ``element.value = v`` updates every view.
    """
    return SyncedElement(SelectControl(options, value=value, label=label))


class SyncedRange(SyncedElement):
    """The element :func:`synced_range` returns.

    ``.value`` is the brushed ``(lo, hi)`` in the axis' units, or the whole axis when
    nothing is brushed; ``set_bars`` redraws the histogram under the brush.
    """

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
        """New bar heights, one per bin; the axis and the brush stay.

        ``current``, if given, is drawn over them on the same scale, like a crossfilter
        count; ``label`` replaces the label.
        """
        widget = self.widget
        with widget.hold_sync():
            widget.bins = {**widget.bins, "count": [float(c) for c in counts]}
            widget.current = (None if current is None else
                              {"x": widget.bins["x"], "count": [float(c) for c in current]})
            if label is not None:
                widget.label = label


def synced_range(x, counts, *, width=None, value=None, label: str = "",
                 height: int = 64, snap: bool = False) -> SyncedRange:
    """A brushable histogram whose brush lives in the kernel and shows the same in every view.

    For a range that is not a map filter, such as a time window over data you query.
    ``x`` are the bin starts (numbers, or datetimes/dates for a time axis), ``counts``
    the bar heights, ``width`` the bin width in ``x``'s units (a ``timedelta`` on a time
    axis; default: the spacing of ``x``). ``value`` is an initial ``(lo, hi)``.
    ``snap=True`` snaps the brush's edges to the bins' edges while dragging. The
    element's ``.value`` is ``(lo, hi)`` in ``x``'s units (the whole axis while nothing
    is brushed); a cell referencing it re-runs when the brush changes in any view.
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
