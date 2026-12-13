"""mapso in Shiny for Python (via shinywidgets) - see ShinyMap."""

from .map import ShinyMap

# alias so `from mapso.ui.shiny import Map` reads like the other integrations
Map = ShinyMap

__all__ = ["ShinyMap", "Map"]
