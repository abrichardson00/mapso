"""mapso in Shiny for Python: ``from mapso.shiny import Map``.

``Map`` is :class:`mapso.ui.shiny.ShinyMap`, which turns the map's interactions and filter
changes into Shiny reactive values (via shinywidgets).
"""

from mapso.ui.shiny import ShinyMap

Map = ShinyMap

__all__ = ["Map", "ShinyMap"]
