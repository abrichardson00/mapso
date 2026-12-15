from .map import JupyterMap

# alias so `from mapso.ui.jupyter import Map` reads like the other integrations
Map = JupyterMap

__all__ = ["JupyterMap", "Map"]
