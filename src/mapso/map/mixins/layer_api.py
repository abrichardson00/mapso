"""LayerApiMixin: layer_api methods for Map (see map.py). Mixed into Map; relies on the
shared instance state set up in Map.__init__."""
import time

from mapso.logs import LOGGER
from mapso.map import layer_style
from mapso.map.layers import LAYERS
from mapso.map.layers.layer import KEEP
from mapso.widget.controls import LayerControl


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
        self._sync_layer_control()
        return layer  # so subclasses (e.g. MarimoMap) can add it straight to a live widget

    # ---- restyling a layer after it is added ---------------------------------------

    def _find_layer(self, layer_name: str):
        """(source name, layer) for a layer name (names are unique across the map: they
        are MapLibre layer ids)."""
        for source_name, layers in self.layers.items():
            if layer_name in layers:
                return source_name, layers[layer_name]
        known = [name for layers in self.layers.values() for name in layers]
        raise KeyError(f"no layer {layer_name!r} on this map (layers: {known})")

    def update_layer(self, layer_name: str, *, visible=KEEP, opacity=KEEP, opacity_by=KEEP, color=KEEP,
                     colormap=KEEP, color_by=KEEP, size=KEEP, size_by=KEEP, width=KEEP,
                     width_by=KEEP, height=KEEP, height_by=KEEP, weight=KEEP,
                     weight_by=KEEP, text_by=KEEP):
        """
        Restyle a layer that is already on the map; every view of the map (and every
        view of its layer control) updates. Arguments are those of the ``add_*_layer``
        call that made the layer, plus ``visible``; only the ones passed change, and an
        argument the layer type does not have raises ValueError (a line has ``width``,
        not ``size``).

        Colour: ``color_by="col"`` grades by a column with ``colormap`` (or the current
        palette); ``color="#hex"`` (or ``color_by=None``) makes the layer one colour;
        ``colormap`` alone swaps the palette. ``*_by=None`` turns a graded size (or a faded
        opacity) back into a fixed one. ``opacity_by`` is for circle, line, fill and text
        layers (MapLibre can't grade a heatmap's or an extrusion's opacity).

            m.update_layer("quakes_circle_layer", colormap="Tiepolo", size=5, size_by=None)
        """
        changes = {k: v for k, v in dict(
            visible=visible, opacity=opacity, opacity_by=opacity_by, color=color, colormap=colormap,
            color_by=color_by, size=size, size_by=size_by, width=width, width_by=width_by,
            height=height, height_by=height_by, weight=weight, weight_by=weight_by,
            text_by=text_by,
        ).items() if v is not KEEP}
        source_name, layer = self._find_layer(layer_name)
        updates = layer_style.property_changes(layer, changes)  # validates before changing
        for prop, value, by in updates:
            self._update_layer_property(source_name, layer_name, prop, value, by)
        if "visible" in changes:
            layer.visible = bool(changes["visible"])
            if getattr(self, "m", None) is not None:
                self.m.set_visibility(layer_name, layer.visible)
        LOGGER.info("update_layer %r: %s", layer_name, changes)
        self._sync_layer_control()
        return layer

    def set_layer_type(self, layer_name: str, layer_type: str):
        """
        Draw a layer as another type - circles as a heatmap, polygons as 3D extrusions -
        under the same name, in the same place in the drawing order, without rebuilding
        the map: every view swaps the MapLibre layer in place.

        The map keeps one layer object per type under the name, so switching back
        restores that type's style as it was. A type the layer has not been yet starts
        from the current one's colour and opacity, with that type's default sizes.
        Returns the layer now on the map.
        """
        from mapso.map.layers import LAYERS

        if layer_type not in LAYERS:
            raise ValueError(f"unknown layer type {layer_type!r}; expected one of {sorted(LAYERS)}")
        source_name, old = self._find_layer(layer_name)
        old_type = layer_style.layer_type_of(old)
        if layer_type == old_type:
            return old
        variants = self._layer_variants.setdefault(layer_name, {})
        variants[old_type] = old
        new = variants.get(layer_type)
        if new is None:
            new = LAYERS[layer_type](self.sources[source_name], layer_name)
            layer_style.carry_style(old, new, variants)
            new.maplibre_filter = old.maplibre_filter
            # a heatmap has no single feature under the cursor to describe; any other
            # type takes the tooltip the layer was given (by a non-heatmap variant)
            given = next((v.tooltip for t, v in variants.items() if t != "heatmap"), True)
            new.tooltip = False if layer_type == "heatmap" else given
        else:
            new.visible = old.visible
        self.layers[source_name][layer_name] = new  # same key: same place in the dict

        widget = getattr(self, "m", None)
        if widget is not None:
            above = widget.remove_layer(layer_name)
            self._ensure_widget_tile_source(source_name)
            widget.add_layer(new.to_maplibre(), before_id=above)
            template = self._tooltip_template(new)
            if template is None:
                widget.remove_tooltip(layer_name)
            else:
                widget.add_tooltip(layer_name, template=template)
            if self.filters.get(source_name):
                self._apply_client_side_filter(source_name)
            if not self._is_tiled(source_name):
                self._push_source_data(source_name)  # the GeoJSON this type draws
        LOGGER.info("set_layer_type %r: %s -> %s", layer_name, old_type, layer_type)
        self._sync_layer_control()
        return new

    def layer_control(self, layout: str | None = None) -> LayerControl:
        """
        A synced widget for restyling the map's layers while it is shown: per layer,
        its type (circles, heatmap, labels, lines, fill, 3D extrusion - those that suit
        its geometry; see set_layer_type), visibility, colour (a solid colour, or graded
        by a column with a colormap),
        opacity and the type's sizes (circle size, line width, text size, extrusion
        height, heatmap radius/weight), each optionally graded by a column.

        Like the filter controls, its state lives in the kernel: a change in any view
        goes through ``update_layer`` and is pushed to every view of the map and of the
        control. Built once per map; layers added later appear in it.

        ``layout``: ``"dropdown"`` (the default) shows a layer picker and the picked
        layer's controls, ``"list"`` every layer's controls stacked. None keeps the
        control's current layout.
        """
        if self._layer_control is None:
            self._layer_control = LayerControl(on_edit=self._on_layer_edit)
        if layout is not None:
            self._layer_control.layout = layout
        self._sync_layer_control()
        return self._layer_control

    def _on_layer_edit(self, layer_name: str, changes: dict) -> None:
        """A layer control's edit, from a view: anything wrong is logged and the views
        are put back to the map's actual state (an edit is never half applied)."""
        try:
            if "type" in changes:
                self.set_layer_type(layer_name, str(changes["type"]))
            style = {k: v for k, v in changes.items() if k in layer_style.STYLE_ARGS}
            if style:
                self.update_layer(layer_name, **style)
        except (KeyError, ValueError, TypeError) as err:
            LOGGER.warning("layer control: %s", err)
            if self._layer_control is not None:
                self._layer_control.send_state("layers")

    def _sync_layer_control(self) -> None:
        control = getattr(self, "_layer_control", None)
        if control is None:
            return
        control.colormaps = layer_style.colormap_swatches(self)
        control.set_value(layer_style.layers_state(self))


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
        # a two-column table (column | value) that the tooltip stylesheet aligns and themes
        # (js/src/widget.css: table.mapso-tt); the aggregation count reads as "features"
        rows = "".join(
            f"<tr><th>{'features' if c == 'n_geoms_aggregated' else c}</th><td>{{{{ {c} }}}}</td></tr>"
            for c in cols)
        return f'<table class="mapso-tt">{rows}</table>'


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
                         opacity=None, opacity_by=None, size=None, size_by=None, tooltip=True,
                         name: str | None = None):
        """
        A circle (point) layer. `color` is a fixed solid colour; `colormap` is a colormap name
        used with `color_by` to shade by a column (categorical -> distinct colours, numeric ->
        quantile gradient). `size` is the base circle radius; `size_by` grades it by a column.
        `opacity_by` fades it by a column (see add_line_layer). `tooltip` controls the hover
        tooltip (see add_layer).
        """
        return self.add_layer(source_name, "circle", name, tooltip=tooltip, properties={
            "color": self._color_cfg(color, colormap, color_by),
            "opacity": {"value": opacity, "by": opacity_by},
            "radius": {"value": size, "by": size_by},
        })


    def add_line_layer(self, source_name: str, *, color=None, colormap=None, color_by=None,
                       opacity=None, opacity_by=None, width=None, width_by=None, tooltip=True,
                       name: str | None = None):
        """A line layer. `color` is a fixed colour, `colormap` shades a `color_by` column.
        `width` is the base line width; `width_by` grades it by a column. `opacity_by` fades
        it by a numeric column, from a tenth of `opacity` at the column's min to `opacity`
        at its max - by time, a trajectory fades out back in time. `tooltip`: see add_layer."""
        return self.add_layer(source_name, "line", name, tooltip=tooltip, properties={
            "color": self._color_cfg(color, colormap, color_by),
            "opacity": {"value": opacity, "by": opacity_by},
            "width": {"value": width, "by": width_by},
        })


    def add_fill_layer(self, source_name: str, *, color=None, colormap=None, color_by=None,
                       opacity=None, opacity_by=None, tooltip=True, name: str | None = None):
        """A polygon fill layer. `color` is a fixed colour, `colormap` shades a `color_by`
        column. `opacity_by` fades it by a column (see add_line_layer). `tooltip`: see add_layer."""
        return self.add_layer(source_name, "fill", name, tooltip=tooltip, properties={
            "color": self._color_cfg(color, colormap, color_by),
            "opacity": {"value": opacity, "by": opacity_by},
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
                       color_by=None, opacity=None, size=None, size_by=None, offset=None,
                       halo=None, tooltip=True, name: str | None = None):
        """A text/symbol layer. `text_by` is the column to label each feature with; `color` is a
        fixed colour, `colormap` shades a `color_by` column; `size` is the base font size.
        `offset` moves the label off its point, in ems: ``(0, 1.2)`` puts it below (anchored
        at its top edge), ``(0, -1.2)`` above. `halo` outlines the text in a colour (e.g.
        ``"rgba(0, 0, 0, 0.8)"``) so it reads over any basemap. `tooltip`: see add_layer."""
        properties = {
            "field": {"by": text_by},
            "color": self._color_cfg(color, colormap, color_by),
            "opacity": {"value": opacity},
            "size": {"value": size, "by": size_by},
        }
        if offset is not None:
            dx, dy = offset
            anchor = "top" if dy > 0 else "bottom" if dy < 0 else "left" if dx > 0 \
                else "right" if dx < 0 else "center"
            properties["offset"] = {"value": [dx, dy]}
            properties["anchor"] = {"value": anchor}
        if halo is not None:
            properties["halo-color"] = {"value": halo}
            properties["halo-width"] = {"value": 1.5}
        return self.add_layer(source_name, "text", name, tooltip=tooltip, properties=properties)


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
