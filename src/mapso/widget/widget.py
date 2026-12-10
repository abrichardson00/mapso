"""
MapWidget: the anywidget that draws a mapso map with MapLibre GL.

Why mapso has its own widget rather than py-maplibre's ``maplibre.ipywidget.MapWidget``:
that widget creates the MapLibre map on a DETACHED div (so it measures 0x0 and never
recovers if the host lays the output out late), and its sources/layers/data reach the
browser as one-off ``calls`` messages. A front end that mounts after a message was sent,
or mounts twice, never sees it. That works for a notebook output that renders once,
immediately, and breaks in hosts that mount later or more than once (marimo-studio views,
re-mounted outputs).

Here the PYTHON side owns the map's state - sources (with their current data), layers,
tooltips, projection, controls and draw - and every view asks for a full snapshot once its
style has loaded (see js/src/index.js). Updates are also broadcast as ops so live views
stay in step without resending everything, but an op is never the only copy of anything.

The method names mirror py-maplibre's Map (add_source, add_layer, set_data,
set_paint_property, ...) so mapso's mixins drive either one the same way.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import quote

import anywidget
import traitlets

STATIC = Path(__file__).parent / "static"

# vector tiles served by Python over the widget comm: a source whose tile URL uses this
# scheme is answered by MapWidget.tile_handler (see js/src/index.js: the protocol handler)
TILE_SCHEME = "mapso"


def tile_url(source_id: str, version: int = 0) -> str:
    """The tile URL template of a comm-served vector source. `version` is a cache buster:
    changing it makes MapLibre drop its cached tiles and ask again (after a filter change)."""
    return f"{TILE_SCHEME}://{quote(source_id, safe='')}/{{z}}/{{x}}/{{y}}?v={version}"


# Map(tooltip_style={...}) keys -> the CSS variables the tooltip's stylesheet reads
# (js/src/widget.css). A key may be spelled with "_" or "-"; a "--name" key is passed on.
TOOLTIP_STYLE_VARS = {
    "background": "--mapso-tooltip-bg",
    "color": "--mapso-tooltip-fg",
    "muted": "--mapso-tooltip-muted",
    "accent": "--mapso-tooltip-accent",
    "border": "--mapso-tooltip-border",
    "radius": "--mapso-tooltip-radius",
    "shadow": "--mapso-tooltip-shadow",
    "padding": "--mapso-tooltip-padding",
    "font-family": "--mapso-tooltip-font-family",
    "font-size": "--mapso-tooltip-font-size",
    "max-width": "--mapso-tooltip-max-width",
}


def tooltip_css(style: dict | str | None) -> str:
    """
    The CSS for ``Map(tooltip_style=...)``, scoped by the browser to the map it belongs
    to (it is nested under the map's container, so two maps on a page keep their own).

    - a dict sets the tooltip's theme variables: ``background``, ``color`` (text),
      ``muted`` (column names), ``accent`` (a stripe along the top), ``border``,
      ``radius``, ``shadow``, ``padding``, ``font_family``, ``font_size``, ``max_width``,
      or any ``--custom-property``. Values are CSS (``"var(--brand-bg, #fff)"`` follows
      the host page's theme); a number is pixels.
    - a string is raw CSS, for anything else - e.g.
      ``".mapso-tooltip th { text-transform: uppercase }"``. The tooltip is a MapLibre
      popup with the class ``mapso-tooltip``; mapso's default template is a
      ``table.mapso-tt`` of ``th`` (column) / ``td`` (value) rows.
    """
    if not style:
        return ""
    if isinstance(style, str):
        return style
    decls = []
    for key, value in style.items():
        name = str(key) if str(key).startswith("--") else TOOLTIP_STYLE_VARS.get(str(key).replace("_", "-"))
        if name is None:
            raise ValueError(f"tooltip_style: unknown key {key!r}; expected one of "
                             f"{sorted(TOOLTIP_STYLE_VARS)} or a '--custom-property'")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value = f"{value}px"
        decls.append(f"{name}: {value};")
    return ".mapso-tooltip { " + " ".join(decls) + " }"


def _to_dict(obj: Any) -> Any:
    """A py-maplibre model (Layer, Source, MapOptions, ...) or a plain dict, as a dict."""
    return obj.to_dict() if hasattr(obj, "to_dict") else obj


def _drop_none(d: dict) -> dict:
    return {k: v for k, v in d.items() if v is not None}


class MapWidget(anywidget.AnyWidget):
    _esm = STATIC / "widget.js"
    _css = STATIC / "widget.css"

    # python -> browser (small, synced as state)
    map_options = traitlets.Dict().tag(sync=True)
    height = traitlets.Unicode("500px").tag(sync=True)
    # {"light": style url, "dark": style url}: the basemap follows the host page's light/
    # dark scheme (each view its own page's), swapped in place; {} keeps map_options' style
    basemaps = traitlets.Dict().tag(sync=True)
    # CSS for the hover tooltips (see tooltip_css): synced state, so a late view has it too
    tooltip_css = traitlets.Unicode("").tag(sync=True)

    # browser -> python (interactions; same names/shapes as py-maplibre's widget)
    view_state = traitlets.Dict().tag(sync=True)
    clicked = traitlets.Dict().tag(sync=True)
    draw_features_selected = traitlets.List().tag(sync=True)
    draw_feature_collection_all = traitlets.Dict().tag(sync=True)
    draw_features_created = traitlets.List().tag(sync=True)
    draw_features_updated = traitlets.List().tag(sync=True)
    draw_features_deleted = traitlets.List().tag(sync=True)

    def __init__(self, map_options: Any = None, height: int | str = 500,
                 tooltip_style: dict | str | None = None, **kwargs):
        options = _drop_none(_to_dict(map_options) or {})
        if isinstance(height, int):
            height = f"{height}px"
        super().__init__(map_options=options, height=height,
                         tooltip_css=tooltip_css(tooltip_style), **kwargs)
        # the map's state; every view is (re)built from this - see snapshot()
        self._projection: str | None = None
        self._controls: list[dict] = []
        self._draw: dict | None = None
        self._sources: dict[str, dict] = {}
        self._layers: dict[str, dict] = {}  # insertion order = draw order
        self._tooltips: dict[str, str] = {}
        self._answered_views: set[str] = set()
        # answers the browser's vector-tile requests: (source id, z, x, y) -> MVT bytes
        self.tile_handler: Callable[[str, int, int, int], bytes] | None = None
        self.on_msg(self._on_frontend_msg)

    # ---- state + transport ------------------------------------------------------------

    def snapshot(self) -> dict:
        """Everything a freshly mounted view needs to show the map as it is now."""
        view = self.view_state or {}
        return {
            "projection": self._projection,
            "controls": self._controls,
            "draw": self._draw,
            "sources": self._sources,
            "layers": list(self._layers.values()),
            "tooltips": self._tooltips,
            "draw_collection": self.draw_feature_collection_all or None,
            "view": {k: view.get(k) for k in ("center", "zoom", "bearing", "pitch")} if view else None,
        }

    def _on_frontend_msg(self, _widget, content, _buffers):
        if isinstance(content, dict) and content.get("type") == "tile":
            self._answer_tile(content)
            return
        if isinstance(content, dict) and content.get("type") == "ready":
            view = content.get("view")
            # a view repeats "ready" until it hears back, and while the kernel is busy (a
            # long build) those repeats queue up. Answer each view ONCE: every snapshot
            # carries all the GeoJSON, so answering the backlog multiplies the payload.
            if view in self._answered_views:
                return
            self._answered_views.add(view)
            self.send({"type": "snapshot", "view": view, "state": self.snapshot()})

    def _answer_tile(self, request: dict) -> None:
        """Answer one vector-tile request: the MVT bytes go back as a binary buffer (no
        base64, no JSON), tagged with the request id so only the asking view uses them."""
        reply = {"type": "tile", "id": request.get("id")}
        try:
            if self.tile_handler is None:
                raise RuntimeError("no tile handler on this widget")
            data = self.tile_handler(str(request["source"]), int(request["z"]),
                                     int(request["x"]), int(request["y"]))
        except Exception as err:  # the browser shows an empty tile and logs this
            self.send({**reply, "error": f"{type(err).__name__}: {err}"})
            return
        self.send(reply, buffers=[data])

    def _op(self, op: str, *args) -> None:
        """Tell live views about a change (the state is already updated by the caller)."""
        self.send({"type": "op", "op": op, "args": list(args)})

    # ---- the py-maplibre-style API mapso uses ----------------------------------------

    def set_projection(self, type: str = "mercator") -> None:
        self._projection = str(type)
        self._op("setProjection", self._projection)

    def add_control(self, control: Any, position: str | None = None) -> None:
        """Add a MapLibre control, given by name ("FullscreenControl") or as a py-maplibre
        control object."""
        if isinstance(control, str):
            name, options = control, {}
        else:
            name, options = type(control).__name__, _to_dict(control) or {}
            position = position or getattr(control, "position", None)
        spec = {"type": name, "options": options, "position": str(position or "top-right")}
        if spec not in self._controls:
            self._controls.append(spec)
            self._op("addControl", spec)

    def add_mapbox_draw(self, options: Any = None, position: str = "top-left") -> None:
        """Add polygon drawing (mapbox-gl-draw). Defaults to polygon + trash only, the
        shapes mapso's polygon selection understands."""
        opts = _to_dict(options) if options is not None else {
            "displayControlsDefault": False,
            "controls": {"polygon": True, "trash": True},
        }
        self._draw = {"options": opts, "position": str(position)}
        self._op("addDraw", self._draw)

    def add_source(self, id: str, source: Any) -> None:
        spec = _to_dict(source)
        self._sources[id] = spec
        self._op("addSource", id, spec)

    def add_layer(self, layer: Any, before_id: str | None = None) -> None:
        spec = _drop_none(copy.copy(_to_dict(layer)))
        # an inline source becomes a named source with the layer's id (what MapLibre does
        # itself), so set_data(layer_id, ...) updates it and the snapshot holds it once
        if isinstance(spec.get("source"), dict):
            self.add_source(spec["id"], spec["source"])
            spec["source"] = spec["id"]
        spec["paint"] = dict(spec.get("paint") or {})
        spec["layout"] = dict(spec.get("layout") or {})
        self._layers[spec["id"]] = spec
        if before_id is not None and before_id in self._layers:
            # keep the snapshot's order in line with what MapLibre will draw
            ordered = {}
            for key, value in self._layers.items():
                if key == before_id:
                    ordered[spec["id"]] = spec
                if key != spec["id"]:
                    ordered[key] = value
            self._layers = ordered
        self._op("addLayer", spec, before_id)

    def remove_layer(self, layer_id: str) -> str | None:
        """Take a layer off the map (its source stays). Returns the id of the layer drawn
        above it, or None if it was on top (or absent) - pass it as add_layer's before_id
        to put a replacement back in the same place."""
        if layer_id not in self._layers:
            return None
        ids = list(self._layers)
        position = ids.index(layer_id)
        above = ids[position + 1] if position + 1 < len(ids) else None
        del self._layers[layer_id]
        self._op("removeLayer", layer_id)
        return above

    def set_tiles(self, source_id: str, tiles: list[str]) -> None:
        """Point a vector source at new tile URLs (e.g. a new cache-busting version)."""
        if source_id in self._sources:
            self._sources[source_id] = {**self._sources[source_id], "tiles": list(tiles)}
        self._op("setTiles", source_id, list(tiles))

    def set_data(self, source_id: str, data: dict) -> None:
        if source_id in self._sources:
            self._sources[source_id] = {**self._sources[source_id], "data": data}
        self._op("setData", source_id, data)

    def set_paint_property(self, layer_id: str, prop: str, value: Any) -> None:
        if layer_id in self._layers:
            self._layers[layer_id]["paint"][prop] = value
        self._op("setPaintProperty", layer_id, prop, value)

    def set_layout_property(self, layer_id: str, prop: str, value: Any) -> None:
        if layer_id in self._layers:
            self._layers[layer_id]["layout"][prop] = value
        self._op("setLayoutProperty", layer_id, prop, value)

    def set_visibility(self, layer_id: str, visible: bool = True) -> None:
        self.set_layout_property(layer_id, "visibility", "visible" if visible else "none")

    def set_filter(self, layer_id: str, filter_: list | None) -> None:
        if layer_id in self._layers:
            if filter_ is None:
                self._layers[layer_id].pop("filter", None)
            else:
                self._layers[layer_id]["filter"] = filter_
        self._op("setFilter", layer_id, filter_)

    def remove_tooltip(self, layer_id: str) -> None:
        self._tooltips.pop(layer_id, None)
        self._op("removeTooltip", layer_id)

    def set_tooltip_style(self, style: dict | str | None) -> None:
        """Restyle the hover tooltips of every view (see tooltip_css)."""
        self.tooltip_css = tooltip_css(style)

    def add_tooltip(self, layer_id: str, prop: str | None = None, template: str | None = None) -> None:
        """Hover tooltip for a layer: a ``{{ column }}`` template (values are HTML-escaped),
        or a single property's value."""
        if template is None:
            template = f"{{{{ {prop} }}}}" if prop else ""
        self._tooltips[layer_id] = template
        self._op("setTooltip", layer_id, template)
