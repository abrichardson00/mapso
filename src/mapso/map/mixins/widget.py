"""WidgetMixin: widget methods for Map (see map.py). Mixed into Map; relies on the
shared instance state set up in Map.__init__."""

import time

from mapso.logs import LOGGER
from mapso.map.helpers import basemap_style_url
from mapso.map.layers.layer import KEEP
from mapso.widget import MapWidget


class WidgetMixin:

    def _create_maplibre_map(self):
        """
        Create the Maplibre map widget and add all configured sources/layers. Split into
        _create_maplibre_shell() + _populate_maplibre_map() so frontends that need the widget
        to exist before sources are added (e.g. MarimoMap, which IS the widget) can create
        the shell up front and populate it at render time.
        """
        self._create_maplibre_shell()
        self._populate_maplibre_map()

    def _create_maplibre_shell(self):
        """Create an empty Maplibre widget (projection, controls, draw) with no data yet."""
        t = time.perf_counter()
        options = {"style": basemap_style_url(self.theme)}
        if getattr(self, "bounds", None) is not None:
            options["bounds"] = list(self.bounds)
            options["fitBoundsOptions"] = {"padding": 24}
        options.update(getattr(self, "map_options", None) or {})
        # the widget keeps the map's state on the Python side and every view asks for it
        # once mounted (mapso/widget), so sources/layers can be added at any time - before
        # or after the map is displayed, and however many times it is displayed.
        # theme="auto" / (light, dark): every view picks the basemap for its page's scheme
        # and swaps it when the scheme changes (js/src/index.js)
        pair = getattr(self, "theme_pair", None)
        basemaps = ({"light": basemap_style_url(pair[0]), "dark": basemap_style_url(pair[1])}
                    if pair else {})
        self.m: MapWidget = MapWidget(options, height=self.height, basemaps=basemaps,
                                      tooltip_style=getattr(self, "tooltip_style", None))
        self.m.tile_handler = self._serve_tile  # vector tiles (render="mvt"), see TilesMixin

        # "globe" is MapLibre's preset: the sphere ("vertical-perspective") zoomed out,
        # blending to mercator between z11 and z12. Pinning "vertical-perspective" kept the
        # sphere at every zoom, where it loses float precision (lines drawn off the
        # basemap, then partly missing) and requests extra tiles at several coarse zooms
        # to cover the curve: a zoomed-in AIS view slowed to a crawl on globe only.
        self.m.set_projection(type="globe" if self.globe else "mercator")
        self.m.add_control("FullscreenControl")
        if getattr(self, "draw", True):
            self.m.add_mapbox_draw()
        LOGGER.info("map: widget shell created %.3fs", time.perf_counter() - t)

    def _populate_maplibre_map(self):
        """Add the configured sources/layers to the (already created) Maplibre widget."""
        for source_name in self.sources:
            # each layer carries its own copy of its source's data (an inline GeoJSON source,
            # updated by id via set_data(layer_name)), so the source itself is not added:
            # a separate named copy would never be read or updated, only shipped.
            self._ensure_widget_tile_source(source_name)
            for layer in self.layers[source_name].values():
                t = time.perf_counter()
                self.m.add_layer(layer.to_maplibre())
                self._apply_layer_tooltip(layer)
                LOGGER.info("map: add_layer %s %.3fs", layer.name, time.perf_counter() - t)
            if getattr(self.sources[source_name], "has_data", False):
                # a dynamic source whose data was set before the map was shown
                self._push_source_data(source_name)

    def set_tooltip_style(self, style: dict | str | None) -> None:
        """Restyle the hover tooltips, in every view (see ``Map(tooltip_style=...)``)."""
        from mapso.widget.widget import tooltip_css

        tooltip_css(style)  # validate
        self.tooltip_style = style
        if getattr(self, "m", None) is not None:
            self.m.set_tooltip_style(style)

    def _update_layer_property(self, source_name, layer_name, property, value=KEEP, by=KEEP):
        """
        Set one property of a layer and push the resulting paint/layout value to the map
        widget (set_paint_property / set_layout_property), so every view restyles.

        :param property: the layer property ('color', 'opacity', 'radius', 'width', ...)
        :param value: its new value; omitted (KEEP) keeps the current one. None also
            keeps it, as it always has (a None value is never valid).
        :param by: the column the property is graded by; omitted (KEEP) keeps the current
            one, None CLEARS it (a fixed value).
        """

        layer = self.layers[source_name][layer_name]

        if value is KEEP or value is None:
            value = layer.properties[property]["value"]
        if by is KEEP:
            by = layer.properties[property]["by"]

        layer.update_property(property, value, by)
        if getattr(self, "m", None) is None:  # no widget yet: show() renders the new state
            return

        if "is_layout_property" in layer.properties[property] and layer.properties[property]["is_layout_property"]:
            self.m.set_layout_property(
                layer_name,
                layer.to_maplibre_property_name(property),
                layer.properties[property]["to_maplibre_property"](value, by),
            )
        else:
            self.m.set_paint_property(
                layer_name,
                layer.to_maplibre_property_name(property),
                layer.properties[property]["to_maplibre_property"](value, by),
            )

    def show(self) -> MapWidget:
        """
        Build the maplibre widget, wire up interactivity, and return it. The result is
        a plain anywidget, so it displays directly in Jupyter/VS Code/Colab.
        """
        t = time.perf_counter()
        self._create_maplibre_map()
        self.m.observe(self._handle_update, names=self._OBSERVED_TRAITS)
        LOGGER.info("map: show() %.3fs (widget build + sources + layers)", time.perf_counter() - t)
        return self.m
