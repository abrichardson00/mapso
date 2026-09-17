"""LayerApiMixin: layer_api methods for Map (see map.py). Mixed into Map; relies on the
shared instance state set up in Map.__init__."""
import time

from mapso.logs import LOGGER
from mapso.map.layers import LAYERS


class LayerApiMixin:


    def _resolve_layer_name(self, source_name: str, layer_type: str, layer_name: str | None = None) -> str:
        """The dictionary key a layer is stored under: the explicit layer_name, or
        {source_name}_{layer_type}_layer when omitted."""
        if layer_name is None or layer_name == "":
            return f"{source_name}_{layer_type}_layer"
        return layer_name

    def add_layer(self, source_name: str, layer_type: str, layer_name: str | None = None,
                  properties: dict | None = None, maplibre_filter: list | None = None, tooltip=True):
        """
        Add a layer for a data source. Generic, low-level entry point; the per-type helpers
        (add_circle_layer / add_line_layer / add_fill_layer / add_fill_extrusion_layer /
        add_text_layer / add_heatmap_layer / add_geometry_layer) are the friendly way in.

        layer_type is one of: 'fill', 'fill extrusion', 'line', 'circle', 'heatmap', 'text'.

        There is at most ONE layer per name: re-adding an existing name is a no-op (the
        existing layer is returned), so re-running a notebook cell doesn't pile up
        _2/_3 duplicates. To add several layers of the same type to a source, give each
        an explicit, distinct layer_name.

        :param source_name: The source to use for the layer.
        :param layer_type: Which layer type to use.
        :param layer_name: Identifier for the layer; defaults to
            {source_name}_{layer_type}_layer. If a layer with this name already exists this
            is a no-op (the existing layer is returned).
        :param properties: Optional {property: {'value':.., 'by':..}} to set on the layer
            before it's rendered (property names are layer-specific, e.g. 'radius', 'width',
            'color', 'opacity', 'height'). None entries are ignored.
        :param maplibre_filter: Optional static maplibre filter expression baked into the
            layer (e.g. a geometry-type filter, see add_geometry_layer).
        :param tooltip: Hover tooltip. True (default) shows the source's real data columns +
            feature count; a list of column names shows only those; a mustache-template
            string ("{{ col }}") is used verbatim; False disables it.
        """
        layer_name = self._resolve_layer_name(source_name, layer_type, layer_name)

        if layer_name in self.layers[source_name]:
            LOGGER.info("add_layer %r: already exists, no-op", layer_name)
            return self.layers[source_name][layer_name]

        t = time.perf_counter()
        layer = LAYERS[layer_type](self.sources[source_name], layer_name)
        self._apply_layer_properties(layer, properties)
        layer.maplibre_filter = maplibre_filter
        layer.tooltip = tooltip

        self.layers[source_name][layer_name] = layer
        LOGGER.info("add_layer %r: %.3fs (layer object only; widget push logged separately)",
                    layer_name, time.perf_counter() - t)
        return layer  # so subclasses (e.g. MarimoMap) can add it straight to a live widget


    # columns that are internal geometry/aggregation bookkeeping, never shown in a tooltip
    _TOOLTIP_HIDDEN_COLUMNS = {"geom", "centroid", "geom_type", "geom_family", "area",
                               "centroid_lng", "centroid_lat"}


    def _default_tooltip_columns(self, source) -> list[str]:
        """The source's real data columns (dimensions/measures/passthrough) plus the feature
        count, excluding internal geometry/aggregation bookkeeping and measure `_sum` dupes."""
        return [c for c in source.columns
                if c not in self._TOOLTIP_HIDDEN_COLUMNS and not c.endswith("_sum")]


    def _tooltip_template(self, layer) -> str | None:
        """The mustache template for a layer's tooltip, or None to add no tooltip."""
        spec = layer.tooltip
        if not spec:
            return None
        if isinstance(spec, str):
            return spec  # caller-supplied mustache template, used verbatim
        cols = list(spec) if isinstance(spec, (list, tuple)) else self._default_tooltip_columns(layer.source)
        if not cols:
            return None
        return "<br>".join(f"<b>{c}</b>: {{{{ {c} }}}}" for c in cols)


    def _apply_layer_tooltip(self, layer):
        """Register the layer's hover tooltip on the maplibre widget (no-op if disabled)."""
        template = self._tooltip_template(layer)
        if template is not None:
            self.m.add_tooltip(layer.name, template=template)


    @staticmethod
    def _apply_layer_properties(layer, properties: dict):
        """Set {property: {'value':.., 'by':..}} on a layer, skipping None entries."""
        for prop, cfg in (properties or {}).items():
            if cfg is None:
                continue
            if prop not in layer.properties:
                raise ValueError(
                    f"'{type(layer).__name__}' has no '{prop}' property (has: {sorted(layer.properties)})"
                )
            if cfg.get("value") is not None:
                layer.properties[prop]["value"] = cfg["value"]
            if cfg.get("by") is not None:
                layer.properties[prop]["by"] = cfg["by"]


    @staticmethod
    def _color_cfg(color, colormap, color_by):
        """
        Build the 'color' property cfg from the split colour arguments:
          - `colormap` is a colormap NAME, used to shade a `color_by` column;
          - `color` is a fixed solid colour (hex / named), used when nothing is mapped.
        When `color_by` is set the colormap drives it (a solid `color` is ignored); with no
        `color_by`, the solid `color` is used. Leaving both None keeps the layer default.
        """
        return {"value": (colormap if color_by is not None else color), "by": color_by}


    def add_circle_layer(self, source_name: str, *, color=None, colormap=None, color_by=None,
                         opacity=None, size=None, size_by=None, tooltip=True, name: str | None = None):
        """
        A circle (point) layer. `color` is a fixed solid colour; `colormap` is a colormap name
        used with `color_by` to shade by a column (categorical -> distinct colours, numeric ->
        quantile gradient). `size` is the base circle radius; `size_by` grades it by a column.
        `tooltip` controls the hover tooltip (see add_layer).
        """
        return self.add_layer(source_name, "circle", name, tooltip=tooltip, properties={
            "color": self._color_cfg(color, colormap, color_by),
            "opacity": {"value": opacity},
            "radius": {"value": size, "by": size_by},
        })


    def add_line_layer(self, source_name: str, *, color=None, colormap=None, color_by=None,
                       opacity=None, width=None, width_by=None, tooltip=True, name: str | None = None):
        """A line layer. `color` is a fixed colour, `colormap` shades a `color_by` column.
        `width` is the base line width; `width_by` grades it by a column. `tooltip`: see add_layer."""
        return self.add_layer(source_name, "line", name, tooltip=tooltip, properties={
            "color": self._color_cfg(color, colormap, color_by),
            "opacity": {"value": opacity},
            "width": {"value": width, "by": width_by},
        })


    def add_fill_layer(self, source_name: str, *, color=None, colormap=None, color_by=None,
                       opacity=None, tooltip=True, name: str | None = None):
        """A polygon fill layer. `color` is a fixed colour, `colormap` shades a `color_by`
        column. `tooltip`: see add_layer."""
        return self.add_layer(source_name, "fill", name, tooltip=tooltip, properties={
            "color": self._color_cfg(color, colormap, color_by),
            "opacity": {"value": opacity},
        })


    def add_fill_extrusion_layer(self, source_name: str, *, color=None, colormap=None, color_by=None,
                                 opacity=None, height=None, height_by=None, tooltip=True, name: str | None = None):
        """A 3D extruded polygon layer. `color` is a fixed colour, `colormap` shades a
        `color_by` column. `height` is the base extrusion height (metres); `height_by` grades it.
        `tooltip`: see add_layer."""
        return self.add_layer(source_name, "fill extrusion", name, tooltip=tooltip, properties={
            "color": self._color_cfg(color, colormap, color_by),
            "opacity": {"value": opacity},
            "height": {"value": height, "by": height_by},
        })


    def add_text_layer(self, source_name: str, *, text_by=None, color=None, colormap=None,
                       color_by=None, opacity=None, size=None, size_by=None, tooltip=True, name: str | None = None):
        """A text/symbol layer. `text_by` is the column to label each feature with; `color` is a
        fixed colour, `colormap` shades a `color_by` column; `size` is the base font size.
        `tooltip`: see add_layer."""
        return self.add_layer(source_name, "text", name, tooltip=tooltip, properties={
            "field": {"by": text_by},
            "color": self._color_cfg(color, colormap, color_by),
            "opacity": {"value": opacity},
            "size": {"value": size, "by": size_by},
        })


    def add_heatmap_layer(self, source_name: str, *, colormap=None, color=None, opacity=None,
                          weight=None, weight_by=None, size=None, tooltip=False, name: str | None = None):
        """A heatmap layer. `colormap` is the density colormap (`color` accepted as an alias);
        `weight`/`weight_by` set each point's contribution; `size` is the heatmap radius.
        `tooltip` defaults to False (a heatmap has no per-feature target to hover)."""
        return self.add_layer(source_name, "heatmap", name, tooltip=tooltip, properties={
            "color": {"value": colormap if colormap is not None else color},
            "opacity": {"value": opacity},
            "weight": {"value": weight, "by": weight_by},
            "radius": {"value": size},
        })


    # geom_type values (from duckdb ST_GeometryType) grouped by what should render them
    _POINT_TYPES = ["POINT", "MULTIPOINT"]

    _LINE_TYPES = ["LINESTRING", "MULTILINESTRING"]

    _POLYGON_TYPES = ["POLYGON", "MULTIPOLYGON"]


    def add_geometry_layer(self, source_name: str, *, color=None, colormap=None, color_by=None,
                           opacity=None, size=None, size_by=None, width=None, width_by=None,
                           tooltip=True, name: str | None = None):
        """
        Render a mixed-geometry source with the right layer per geometry type, in one call:
        polygons get a fill, lines get a line, and points get circles - each a real sublayer
        filtered by the feature's geom_type. The LINE sublayer also covers polygons, so
        polygon OUTLINES and line features share the same `width`. Returns a dict of the
        created sublayers keyed 'fill'/'line'/'circle'.

        Handy when a source has more than one geometry type (or when you don't want to think
        about which layer type to pick). All the styling args apply to whichever sublayers
        use them (e.g. `width` -> lines + polygon outlines, `size` -> point circles).
        """
        base = name or f"{source_name}_geometry"

        def in_types(types):
            return ["in", ["get", "geom_type"], ["literal", types]]

        color_cfg = self._color_cfg(color, colormap, color_by)
        return {
            "fill": self.add_layer(
                source_name, "fill", f"{base}_fill", tooltip=tooltip,
                properties={"color": color_cfg, "opacity": {"value": opacity}},
                maplibre_filter=in_types(self._POLYGON_TYPES),
            ),
            # lines AND polygon outlines, so line width is consistent across both
            "line": self.add_layer(
                source_name, "line", f"{base}_line", tooltip=tooltip,
                properties={"color": color_cfg, "opacity": {"value": opacity},
                            "width": {"value": width, "by": width_by}},
                maplibre_filter=in_types(self._LINE_TYPES + self._POLYGON_TYPES),
            ),
            "circle": self.add_layer(
                source_name, "circle", f"{base}_circle", tooltip=tooltip,
                properties={"color": color_cfg, "opacity": {"value": opacity},
                            "radius": {"value": size, "by": size_by}},
                maplibre_filter=in_types(self._POINT_TYPES),
            ),
        }
