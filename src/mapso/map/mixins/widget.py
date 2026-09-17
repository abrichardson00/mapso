"""WidgetMixin: widget methods for Map (see map.py). Mixed into Map; relies on the
shared instance state set up in Map.__init__."""

import time

from maplibre import MapOptions
from maplibre.controls import FullscreenControl
from maplibre.ipywidget import MapWidget as MaplibreMap

from mapso.logs import LOGGER
from mapso.map.helpers import basemap_style_url
from mapso.map.sources import ParquetSource

MaplibreMap._use_message_queue = False  # VERY IMPORTANT BUGFIX


def _n_features(geojson_source) -> int:
    """Feature count of a maplibre GeoJSONSource's data dict (-1 if not a dict)."""
    data = getattr(geojson_source, "data", None)
    if isinstance(data, dict):
        return len(data.get("features", []))
    return -1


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
        self.m: MaplibreMap = MaplibreMap(
            MapOptions(style=basemap_style_url(self.theme)),
            max_zoom=(
                15 if self.globe else None
            ),  # ^^^ maplibre layers seem sometimes buggy on globe view > 15  TODO: investigate this properly
            height=self.height,
        )

        # NOTE: Potential bug in py-maplibre, messages like set-projection sometimes dont get set
        # when we create the map object, unless we set this to False. With the queue off,
        # add_call appends to the synced `calls` trait, so sources added before the frontend
        # mounts still arrive (this is what makes shell-then-populate work).
        self.m._use_message_queue = False

        self.m.set_projection(type="vertical-perspective" if self.globe else "mercator")
        self.m.add_control(FullscreenControl())
        self.m.add_mapbox_draw()
        LOGGER.info("map: widget shell created %.3fs", time.perf_counter() - t)

    def _populate_maplibre_map(self):
        """Add the configured sources/layers to the (already created) Maplibre widget."""
        for source_name, source in self.sources.items():
            # DuckDB-backed sources (incl. ParquetSource) register their own source;
            # dynamic sources are wired through their layers instead.
            if isinstance(source, ParquetSource):
                t = time.perf_counter()
                self.m.add_source(source.name, source.maplibre_source)
                LOGGER.info(
                    "map: add_source %s %.3fs (%d features)",
                    source.name,
                    time.perf_counter() - t,
                    _n_features(source.maplibre_source),
                )
                t = time.perf_counter()
                self.m.add_source(source.centroid_name, source.maplibre_centroid_source)
                LOGGER.info("map: add_source %s (centroid) %.3fs", source.centroid_name, time.perf_counter() - t)
            for layer in self.layers[source_name].values():
                t = time.perf_counter()
                self.m.add_layer(layer.to_maplibre())
                self._apply_layer_tooltip(layer)
                LOGGER.info("map: add_layer %s %.3fs", layer.name, time.perf_counter() - t)

        # NOTE: Potential bug in py-maplibre, never gets set to True even after rendering
        # So explicitly set to True here for now, seems to solve problems...
        self.m._rendered = True

    def _update_layer_property(self, source_name, layer_name, property, value=None, by=None):
        """
        Update the properties of a layer, also updating the maplibre map itself
        via 'set_paint_property' or 'set_layout_property' to actually change colors etc

        :param self: Description
        :param source_name: Description
        :param layer_name: Description
        :param property: Description
        :param value: Description
        :param by: Description
        """

        layer = self.layers[source_name][layer_name]

        if value is None:
            value = layer.properties[property]["value"]
        if by is None:
            by = layer.properties[property]["by"]

        layer.update_property(property, value, by)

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

    def show(self) -> MaplibreMap:
        """
        Build the maplibre widget, wire up interactivity, and return it. The result is
        a plain anywidget, so it displays directly in Jupyter/VS Code/Colab.
        """
        t = time.perf_counter()
        self._create_maplibre_map()
        self.m.observe(self.handle_update, names=self.OBSERVED_TRAITS)
        LOGGER.info("map: show() %.3fs (widget build + sources + layers)", time.perf_counter() - t)
        return self.m
