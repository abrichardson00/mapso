"""
The layer control in marimo: ``layer_options(map)`` is ``MarimoMap.layer_control()``.

It used to be a ``mo.ui.dictionary`` of marimo dropdowns, sliders and a colormap table.
Those keep their value in the browser that set it (see filter_options.py), so a colour
picked in one view never showed in another, and the table could not even start from the
layer's colormap. The control is now a synced widget (``mapso.widget.controls.
LayerControl``) whose state is the map's layers.
"""

from __future__ import annotations

from mapso.map import Map
from mapso.ui.marimo.filter_options import SyncedElement, synced_element


def layer_options(map: Map, layout: str | None = None) -> SyncedElement:
    """The map's layer control as a reactive marimo element (see ``Map.layer_control``):
    restyle any layer from any view; every view of the map and the control follows.
    ``layout``: "dropdown" (a layer picker; the default) or "list"."""
    return synced_element(map, "__layers__", Map.layer_control(map, layout))
