"""Map's layer methods: adding, restyling and switching layers, and the layer control."""
import time

from mapso.logs import LOGGER
from mapso.map import layer_style
from mapso.map.layers import LAYERS
from mapso.map.layers.layer import KEEP
from mapso.widget.controls import LayerControl


class LayerApiMixin:


    def _resolve_layer_name(self, source_name: str, layer_type: str, layer_name: str | None = None) -> str:
        """The layer's key: layer_name, or {source_name}_{layer_type}_layer."""
        if layer_name is None or layer_name == "":
            return f"{source_name}_{layer_type}_layer"
        return layer_name

    def add_layer(self, source_name: str, layer_type: str, layer_name: str | None = None,
                  properties: dict | None = None, maplibre_filter: list | None = None, tooltip=True):
        """
        Add a layer for a data source. The ``add_*_layer`` helpers are the friendlier way in.

        There is one layer per name: re-adding an existing name returns the existing layer,
        so re-running a notebook cell is safe. To stack several layers of the same type on
        a source, give each its own layer_name.

        :param source_name: the source the layer draws.
        :param layer_type: 'fill', 'fill extrusion', 'line', 'circle', 'heatmap' or 'text'.
        :param layer_name: the layer's name; defaults to {source_name}_{layer_type}_layer.
        :param properties: optional {property: {'value':.., 'by':..}} to set on the layer
            (names are layer-specific, e.g. 'radius', 'width', 'color', 'opacity',
            'height'). None entries are ignored.
        :param maplibre_filter: an optional static MapLibre filter expression for the layer
            (e.g. a geometry-type filter, see add_geometry_layer).
        :param tooltip: the hover tooltip. True (default) shows the source's data columns
            and feature count; a list of column names shows only those; a template string
            ("{{ col }}") is used as it is; False disables it.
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
        return layer  # subclasses add it straight to a live widget

    # ---- restyling a layer after it is added ---------------------------------------

    def _find_layer(self, layer_name: str):
        """(source name, layer) for a layer name, unique across the map."""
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
        Restyle a layer already on the map, in every view of the map and its layer control.

        Arguments are those of the ``add_*_layer`` call that made the layer, plus
        ``visible``; only the ones passed change. An argument the layer type does not have
        raises ValueError (a line has ``width``, not ``size``).

        Colour: ``color_by="col"`` grades by a column with ``colormap`` (or the current
        palette); ``color="#hex"`` (or ``color_by=None``) makes the layer one colour;
        ``colormap`` alone swaps the palette. ``*_by=None`` turns a graded size (or a faded
        opacity) back into a fixed one. ``opacity_by`` is for circle, line, fill and text
        layers only.

            m.update_layer("quakes_circle_layer", colormap="Tiepolo", size=5, size_by=None)
        """
        changes = {
            "visible": visible, "opacity": opacity, "opacity_by": opacity_by, "color": color,
            "colormap": colormap, "color_by": color_by, "size": size, "size_by": size_by,
            "width": width, "width_by": width_by, "height": height, "height_by": height_by,
            "weight": weight, "weight_by": weight_by, "text_by": text_by,
        }
        changes = {k: v for k, v in changes.items() if v is not KEEP}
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
        Draw a layer as another type (circles as a heatmap, polygons as 3D extrusions),
        keeping its name and place in the drawing order.

        Switching back restores that type's earlier style. A type the layer has not been
        yet starts from the current colour and opacity. Returns the layer now on the map.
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
            # heatmaps get no tooltip; other types take the one a non-heatmap variant had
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
        A synced widget for restyling the map's layers while it is shown.

        Per layer it sets the type (those that suit its geometry), visibility, colour
        (solid, or graded by a column with a colormap), opacity and the type's sizes, each
        optionally graded by a column. A change in any view goes through ``update_layer``
        and reaches every view. Built once per map; layers added later appear in it.

        :param layout: ``"dropdown"`` (default) shows a layer picker and the picked
            layer's controls, ``"list"`` every layer's controls stacked. None keeps the
            current layout.
        """
        if self._layer_control is None:
            self._layer_control = LayerControl(on_edit=self._on_layer_edit)
        if layout is not None:
            self._layer_control.layout = layout
        self._sync_layer_control()
        return self._layer_control

    def _on_layer_edit(self, layer_name: str, changes: dict) -> None:
        """Apply a layer control edit; a refused one is logged and the views reset."""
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


    _TOOLTIP_HIDDEN_COLUMNS = {"geom", "centroid", "geom_type", "geom_family", "area",
                               "centroid_lng", "centroid_lat"}


    def _default_tooltip_columns(self, source) -> list[str]:
        """The source's data columns and feature count, without bookkeeping or `_sum` columns."""
        return [c for c in source.columns
                if c not in self._TOOLTIP_HIDDEN_COLUMNS and not c.endswith("_sum")]


    def _tooltip_template(self, layer) -> str | None:
        """The template for a layer's tooltip, or None for no tooltip."""
        spec = layer.tooltip
        if not spec:
            return None
        if isinstance(spec, str):
            return spec
        cols = list(spec) if isinstance(spec, (list, tuple)) else self._default_tooltip_columns(layer.source)
        if not cols:
            return None
        # styled by table.mapso-tt in js/src/widget.css
        rows = "".join(
            f"<tr><th>{'features' if c == 'n_geoms_aggregated' else c}</th><td>{{{{ {c} }}}}</td></tr>"
            for c in cols)
        return f'<table class="mapso-tt">{rows}</table>'


    def _apply_layer_tooltip(self, layer):
        """Register the layer's hover tooltip on the widget, if it has one."""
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
        """The 'color' property cfg: `colormap` with a `color_by` column, else `color`."""
        return {"value": (colormap if color_by is not None else color), "by": color_by}


    def add_circle_layer(self, source_name: str, *, color=None, colormap=None, color_by=None,
                         opacity=None, opacity_by=None, size=None, size_by=None, tooltip=True,
                         name: str | None = None):
        """
        A circle (point) layer. `color` is a fixed colour; `colormap` shades a `color_by`
        column (categorical: distinct colours, numeric: quantile gradient). `size` is the
        circle radius; `size_by` grades it by a column. `opacity_by` fades it by a column
        (see add_line_layer). `tooltip`: see add_layer.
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
        Draw a mixed-geometry source with a layer per geometry type: a fill for polygons, a
        line for lines and polygon outlines, circles for points.

        Each styling argument applies to the sublayers that use it (`width` to lines and
        polygon outlines, `size` to circles). Returns the sublayers keyed
        'fill'/'line'/'circle'.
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
