"""Synced control widgets: a brushable histogram (``RangeControl``), a clickable category
list (``CategoryControl``), a one-of-many ``SelectControl`` and a ``LayerControl``.

Each keeps its value in Python and pushes every change to every open view, since marimo
never forwards a view's input value to the other views.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import anywidget
import traitlets

STATIC = Path(__file__).parent / "static"


class SyncedControl(anywidget.AnyWidget):
    """Base class: one value trait (``VALUE_TRAIT``) broadcast to every view on change."""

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
        """Run ``callback(new_value)`` whenever the value changes, from any view or from
        Python. Returns self."""
        self._callbacks.append(callback)
        return self

    def set_value(self, value: Any, notify: bool = True) -> None:
        """Set the value from Python, updating every view. ``notify=False`` skips the
        on_change callbacks."""
        if not notify:
            self._silent += 1
        try:
            setattr(self, self.VALUE_TRAIT, value)
        finally:
            if not notify:
                self._silent -= 1

    def _from_frontend(self, name: str) -> bool:
        # ipywidgets locks the properties a front-end write is setting
        lock = getattr(self, "_property_lock", None) or {}
        return name in lock

    def _on_value_change(self, change: dict) -> None:
        name = change["name"]
        from_view = self._from_frontend(name)
        if not self._silent:
            for callback in self._callbacks:
                callback(change["new"])
        if from_view:
            # ipywidgets/marimo don't echo a view's write to the other views
            self.send_state(name)


class RangeControl(SyncedControl):
    """A histogram with an x brush, for a numeric or timestamp range.

    Values are numbers, or epoch milliseconds for timestamps (naive = UTC). ``domain`` is
    ``[min, max]``; ``bins`` is ``{"x": [bin starts], "count": [...], "width": w}``;
    ``current`` is the same shape re-counted for the map's state, or None; ``selection``
    is ``[lo, hi]`` or None (no brush). ``snap`` is a step the brush's edges snap to.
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
    """Restyle the map's layers: visibility, colour, opacity and sizes, per layer.

    ``layers`` is every layer's state and ``colormaps`` the palettes on offer. A view
    sends ``{"type": "edit", "layer": id, "changes": {...}}`` (``Map.update_layer``
    arguments); the map applies it and sets ``layers``, which reaches every view.
    """

    control = traitlets.Unicode("layers").tag(sync=True)
    layers = traitlets.List().tag(sync=True)
    colormaps = traitlets.List().tag(sync=True)
    #: "dropdown": pick one layer to edit (per view); "list": every layer, stacked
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
