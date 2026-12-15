"""mapso in Jupyter: ``from mapso.jupyter import Map``.

``Map`` is :class:`mapso.ui.jupyter.JupyterMap`, a displayable map whose selections come
back as callbacks or as outputs that refresh themselves.
"""

from mapso.ui.jupyter import JupyterMap

Map = JupyterMap

__all__ = ["Map", "JupyterMap"]
