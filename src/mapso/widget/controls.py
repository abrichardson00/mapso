"""
Synced control widgets: a brushable histogram (``RangeControl``), a clickable category
list (``CategoryControl``) and a one-of-many ``SelectControl``.

They exist because marimo keeps an input element's value in the browser that set it: the
kernel receives the value and stores it, but never sends it on to the OTHER open views
(a second notebook tab, a marimo-studio view). A brush dragged in one view filters the
map everywhere, while the other views' charts keep showing no brush. So, like
``MapWidget``, these controls keep their value in PYTHON and push it to every view:

- the value is a synced trait (``selection`` / ``selected`` / ``value``), so a view that
  mounts later gets the current value with the model's state;
- when a view writes a new value, the kernel applies it (``on_change`` callbacks - the
  map's filter binding lives there) and then re-sends the trait to EVERY view with
  ``send_state``. ipywidgets suppresses that echo by default (the value "came from the
  front end"), and marimo drops the ``echo_update`` it would otherwise send, which is
  exactly why the other views never heard about it;
- the JS ignores an update equal to what it already shows, so the round trip ends there.

Anything that must look the same in every view has to come from state the kernel owns.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import anywidget
import traitlets

STATIC = Path(__file__).parent / "static"


class SyncedControl(anywidget.AnyWidget):
    """Base class: one value trait (``VALUE_TRAIT``) owned by Python and broadcast to
    every view whenever it changes, however it changed."""

    _esm = STATIC / "controls.js"
    _css = STATIC / "controls.css"

    #: which renderer the JS picks (set per subclass)
    control = traitlets.Unicode("").tag(sync=True)
    label = traitlets.Unicode("").tag(sync=True)

    VALUE_TRAIT = "value"

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self._callbacks: list[Callable[[Any], None]] = []
        self._silent = 0
        self.observe(self._on_value_change, names=[self.VALUE_TRAIT])

    @property
    def current_value(self) -> Any:
        return getattr(self, self.VALUE_TRAIT)

    def on_change(self, callback: Callable[[Any], None]) -> SyncedControl:
        """Run ``callback(new_value)`` whenever the value changes - from any view, or
        from Python. Returns self so calls can be chained."""
        self._callbacks.append(callback)
        return self

    def set_value(self, value: Any, notify: bool = True) -> None:
        """Set the value from Python. Every view is updated (a trait change is synced);
        ``notify=False`` skips the on_change callbacks, for callers that are mirroring
        state they already applied (the map pushing its filter into the control)."""
        if not notify:
            self._silent += 1
        try:
            setattr(self, self.VALUE_TRAIT, value)
        finally:
            if not notify:
                self._silent -= 1

    def _from_frontend(self, name: str) -> bool:
        # ipywidgets locks the properties a front-end write is currently setting, so the
        # echo of that write is not sent back. That lock is how we know the change came
        # from a view rather than from Python.
        lock = getattr(self, "_property_lock", None) or {}
        return name in lock

    def _on_value_change(self, change: dict) -> None:
        name = change["name"]
        from_view = self._from_frontend(name)
        if not self._silent:
            for callback in self._callbacks:
                callback(change["new"])
        if from_view:
            # a Python-initiated change was already synced by traitlets; a view's write
            # is NOT echoed by ipywidgets/marimo, so send it to every view ourselves
            self.send_state(name)


class RangeControl(SyncedControl):
    """A histogram with an x brush, for a numeric or timestamp range.

    Wire units: numbers as-is, timestamps as epoch milliseconds (naive timestamps are
    taken as UTC). ``domain`` is ``[min, max]``; ``bins`` is ``{"x": [bin starts],
    "count": [...], "width": bin width}``; ``current`` holds the same shape re-counted for
    the current map state (crossfilter) or None; ``selection`` is ``[lo, hi]`` or None
    (no brush = the whole domain). ``snap``, when set, is a step (wire units) the brush's
    edges snap to while it is dragged, counted from the domain's start.
    """

    control = traitlets.Unicode("range").tag(sync=True)
    kind = traitlets.Unicode("number").tag(sync=True)  # "number" | "time"
    domain = traitlets.List().tag(sync=True)
    bins = traitlets.Dict().tag(sync=True)
    current = traitlets.Dict(allow_none=True, default_value=None).tag(sync=True)
    selection = traitlets.List(allow_none=True, default_value=None).tag(sync=True)
    height = traitlets.Int(64).tag(sync=True)
    snap = traitlets.Float(allow_none=True, default_value=None).tag(sync=True)

    VALUE_TRAIT = "selection"


class CategoryControl(SyncedControl):
    """A list of values with count bars; clicking toggles a value in ``selected``.

    ``options`` is ``[{"value": v, "count": n}, ...]`` (count may be None); ``current``
    maps ``str(value)`` to its count for the current map state (crossfilter) or None.
    """

    control = traitlets.Unicode("category").tag(sync=True)
    options = traitlets.List().tag(sync=True)
    current = traitlets.Dict(allow_none=True, default_value=None).tag(sync=True)
    selected = traitlets.List().tag(sync=True)

    VALUE_TRAIT = "selected"


class SelectControl(SyncedControl):
    """One value out of ``options`` (``[{"label": ..., "value": ...}, ...]``)."""

    control = traitlets.Unicode("select").tag(sync=True)
    options = traitlets.List().tag(sync=True)
    value = traitlets.Any(allow_none=True, default_value=None).tag(sync=True)

    VALUE_TRAIT = "value"

    def __init__(self, options, value: Any = None, label: str = "", **kwargs):
        """``options``: a ``{label: value}`` dict, or a list of values (label = str(value))
        or of ``{"label", "value"}`` dicts. ``value`` defaults to the first option."""
        if isinstance(options, dict):
            opts = [{"label": str(k), "value": v} for k, v in options.items()]
        else:
            opts = [o if isinstance(o, dict) and "value" in o else {"label": str(o), "value": o}
                    for o in options]
        if value is None and opts:
            value = opts[0]["value"]
        super().__init__(options=opts, value=value, label=label, **kwargs)


class LayerControl(SyncedControl):
    """Restyle the map's layers: per layer, visibility, colour (solid, or graded by a
    column with a colormap), opacity and the layer type's sizes.

    ``layers`` is the state of every layer (``mapso.map.layer_style.layer_state``) and
    ``colormaps`` the palettes on offer (``[{"name", "colors"}]``). A view never writes
    ``layers`` itself: it sends ``{"type": "edit", "layer": id, "changes": {...}}``,
    whose changes are ``Map.update_layer`` arguments. The map applies them and sets
    ``layers`` from its own state, which reaches every view - so a slider dragged in one
    view moves in every other, and an edit the map refuses snaps back.
    """

    control = traitlets.Unicode("layers").tag(sync=True)
    layers = traitlets.List().tag(sync=True)
    colormaps = traitlets.List().tag(sync=True)
    #: "dropdown": pick a layer, edit that one (each view picks its own); "list": every
    #: layer's controls, stacked. One layer shows no picker either way.
    layout = traitlets.Enum(["dropdown", "list"], default_value="dropdown").tag(sync=True)

    VALUE_TRAIT = "layers"

    def __init__(self, on_edit: Callable[[str, dict], None] | None = None, **kwargs):
        super().__init__(**kwargs)
        self._on_edit = on_edit
        self.on_msg(self._on_frontend_msg)

    def _on_frontend_msg(self, _widget, content, _buffers) -> None:
        if not isinstance(content, dict) or content.get("type") != "edit":
            return
        changes = content.get("changes")
        if self._on_edit is not None and isinstance(changes, dict):
            self._on_edit(str(content.get("layer")), changes)
