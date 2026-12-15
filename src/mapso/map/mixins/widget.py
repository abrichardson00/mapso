"""WidgetMixin: building Map's MapLibre widget."""

import time

from mapso.logs import LOGGER
from mapso.map.helpers import basemap_style_url
from mapso.map.layers.layer import KEEP
from mapso.widget import MapWidget


class WidgetMixin:

    def _create_maplibre_map(self):
        """Create the MapLibre widget and add every configured source and layer."""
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
        # theme="auto" / (light, dark): each view picks the basemap for its page's scheme
        pair = getattr(self, "theme_pair", None)
        basemaps = ({"light": basemap_style_url(pair[0]), "dark": basemap_style_url(pair[1])}
                    if pair else {})
        self.m: MapWidget = MapWidget(options, height=self.height, basemaps=basemaps,
                                      tooltip_style=getattr(self, "tooltip_style", None))
        self.m.tile_handler = self._serve_tile  # vector tiles (render="mvt")

        # "globe" blends to mercator past z11; "vertical-perspective" loses float
        # precision zoomed in
        self.m.set_projection(type="globe" if self.globe else "mercator")
        self.m.add_control("FullscreenControl")
        if getattr(self, "draw", True):
            self.m.add_mapbox_draw()
        LOGGER.info("map: widget shell created %.3fs", time.perf_counter() - t)

    def _populate_maplibre_map(self):
        """Add the configured sources/layers to the (already created) Maplibre widget."""
        for source_name in self.sources:
            # each GeoJSON layer carries its own copy of the data, so only tile sources are added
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
        """Set one layer property and push its paint/layout value to the widget.

        `value` omitted or None keeps the current value; `by` omitted keeps the graded
        column, None clears it.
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
        """Build the MapLibre widget, wire up interactivity, and return it (an anywidget)."""
        t = time.perf_counter()
        self._create_maplibre_map()
        self.m.observe(self._handle_update, names=self._OBSERVED_TRAITS)
        LOGGER.info("map: show() %.3fs (widget build + sources + layers)", time.perf_counter() - t)
        return self.m
