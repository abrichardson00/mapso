"""The layer control in marimo: ``layer_options(map)`` is ``MarimoMap.layer_control()``."""

from __future__ import annotations

from mapso.map import Map
from mapso.ui.marimo.filter_options import SyncedElement, synced_element


def layer_options(map: Map, layout: str | None = None) -> SyncedElement:
    """The map's layer control as a reactive marimo element (see ``Map.layer_control``).

    ``layout``: "dropdown" (a layer picker; the default) or "list".
    """
    return synced_element(map, "__layers__", Map.layer_control(map, layout))
