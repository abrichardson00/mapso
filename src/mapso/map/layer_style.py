"""
Layer styling after a layer is added: what can be changed per layer type
(``STYLE_ARGS``), how ``Map.update_layer`` maps its friendly arguments onto layer
properties, and the state a layer control (``mapso.widget.controls.LayerControl``) shows.

The arguments are the ones ``add_*_layer`` take (``color``, ``colormap``, ``color_by``,
``opacity``, ``size``/``size_by``, ``width``/``width_by``, ``height``/``height_by``,
``weight``/``weight_by``, ``text_by``) plus ``visible``. Which property an argument sets
depends on the layer type (``size`` is a circle's radius but a text layer's font size),
so the table below is the single place that says so - both ``update_layer`` and the
control are built from it.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache
from typing import TYPE_CHECKING, Any

import matplotlib.colors as mcolors

from mapso.config import DUCKDB_NUMERIC_TYPES
from mapso.map.config import COLORMAPS
from mapso.map.helpers import resolve_cmap
from mapso.map.layers import (
    CircleLayer,
    FillExtrusionLayer,
    HeatmapLayer,
    Layer,
    LineLayer,
    TextLayer,
)

if TYPE_CHECKING:
    from mapso.map import Map

# colours sampled per colormap for a control's swatch
SWATCH_COLORS = 7

# a layer's first blend (a two-colour colormap) before it has had one: both ends of its
# palette, so switching a control from a palette to a blend keeps the look
def default_blend(palette: str = COLORMAPS[0]) -> list[str]:
    colors = colormap_colors(palette) or colormap_colors(COLORMAPS[0])
    return [colors[0], colors[-1]]


@dataclass(frozen=True)
class SizeSpec:
    """One numeric property a layer control offers: the update_layer argument that sets
    it, the layer property behind it, a slider range, and whether it can be graded by a
    column (the argument ``{arg}_by``)."""

    arg: str
    prop: str
    label: str
    min: float
    max: float
    step: float
    by: bool


# per layer class (first match wins): the numeric properties a user can change
SIZE_SPECS: list[tuple[type[Layer], list[SizeSpec]]] = [
    (HeatmapLayer, [SizeSpec("size", "radius", "Radius", 1, 60, 1, by=False),
                    SizeSpec("weight", "weight", "Weight", 0.1, 10, 0.1, by=True)]),
    (CircleLayer, [SizeSpec("size", "radius", "Size", 0.5, 20, 0.5, by=True)]),
    (LineLayer, [SizeSpec("width", "width", "Width", 0.5, 12, 0.5, by=True)]),
    (TextLayer, [SizeSpec("size", "size", "Text size", 6, 40, 1, by=True)]),
    (FillExtrusionLayer, [SizeSpec("height", "height", "Height (m)", 0, 20000, 100, by=True)]),
]

# every argument update_layer accepts (the control's edits are checked against this too)
STYLE_ARGS = frozenset({
    "visible", "opacity", "opacity_by", "color", "colormap", "color_by", "text_by",
    "size", "size_by", "width", "width_by", "height", "height_by", "weight", "weight_by",
})

FEATURE_COUNT = "n_geoms_aggregated"

# layer types (LAYERS keys) as a control names them, in the order it offers them
LAYER_TYPE_LABELS = {
    "circle": "Circles",
    "heatmap": "Heatmap",
    "text": "Labels",
    "line": "Lines",
    "fill": "Fill",
    "fill extrusion": "3D extrusion",
}
# which types draw something for each geometry family: circles, heatmaps and labels sit on
# a feature's centroid, so they suit every family; lines and fills need the real shapes
TYPES_FOR_FAMILY = {
    "POINT": ("circle", "heatmap", "text"),
    "LINE": ("line", "circle", "heatmap", "text"),
    "POLYGON": ("fill", "fill extrusion", "line", "circle", "heatmap", "text"),
}
_FAMILY_OF = {"POINT": "POINT", "MULTIPOINT": "POINT", "LINESTRING": "LINE",
              "MULTILINESTRING": "LINE", "POLYGON": "POLYGON", "MULTIPOLYGON": "POLYGON"}


def layer_type_of(layer: Layer) -> str:
    """A layer's type as add_layer names it ('circle', 'fill extrusion', ...)."""
    from mapso.map.layers import LAYERS

    return next(key for key, cls in LAYERS.items() if type(layer) is cls)


def layer_types_for(source) -> list[str]:
    """The layer types that draw something for a source, from its geometry types (every
    type when they are unknown)."""
    col = getattr(source, "columns", {}).get("geom_type") or {}
    values = col.get("distinct_values")
    families = {_FAMILY_OF.get(str(v).upper()) for v in (list(values) if values is not None else [])}
    families.discard(None)
    if not families:
        return list(LAYER_TYPE_LABELS)
    wanted = {t for f in families for t in TYPES_FOR_FAMILY[f]}
    return [t for t in LAYER_TYPE_LABELS if t in wanted]


def carry_style(old: Layer, new: Layer, variants: dict[str, Layer]) -> None:
    """Start a newly made layer of another type from the old one's look: its colour (a
    heatmap takes the palette; leaving a heatmap, the colour column comes from another
    type the layer has been), opacity, visibility and remembered colours."""
    for attr in ("_last_colormap", "_last_solid", "_last_blend", "_last_color_by"):
        if hasattr(old, attr):
            setattr(new, attr, getattr(old, attr))
    color = old.properties["color"]
    new.properties["opacity"]["value"] = old.properties["opacity"]["value"]
    palette = color["value"] if is_colormap(color["value"]) else (
        getattr(old, "_last_colormap", None) or COLORMAPS[0])
    if isinstance(new, HeatmapLayer):
        new.properties["color"]["value"] = palette
    elif isinstance(old, HeatmapLayer):
        graded = next((v.properties["color"]["by"] for v in variants.values()
                       if not isinstance(v, HeatmapLayer)), None)
        new.properties["color"].update(value=palette, by=graded)
    else:
        new.properties["color"].update(value=color["value"], by=color["by"])
    new.visible = old.visible


def fades_opacity(layer: Layer) -> bool:
    """Whether the layer's opacity can be graded by a column (`opacity_by`): MapLibre's
    heatmap-opacity and fill-extrusion-opacity are not data-driven."""
    return not isinstance(layer, (HeatmapLayer, FillExtrusionLayer))


def size_specs(layer: Layer) -> list[SizeSpec]:
    for cls, specs in SIZE_SPECS:
        if isinstance(layer, cls):
            return specs
    return []


def colormap_colors(value: Any) -> tuple[str, ...] | None:
    """A colormap's colours, sampled evenly (for a swatch), or None if `value` is not a
    colormap (a pypalettes name, or a blend: a list of colours) - i.e. a solid colour."""
    if isinstance(value, (list, tuple)):
        value = tuple(value)
    elif not isinstance(value, str):
        return None
    return _colormap_colors(value)


@cache
def _colormap_colors(value: str | tuple) -> tuple[str, ...] | None:
    cmap = resolve_cmap(list(value) if isinstance(value, tuple) else value)
    if cmap is None:
        return None
    n = SWATCH_COLORS - 1
    return tuple(mcolors.to_hex(cmap(i / n), keep_alpha=False) for i in range(SWATCH_COLORS))


def is_colormap(value: Any) -> bool:
    return colormap_colors(value) is not None


def is_blend(value: Any) -> bool:
    return isinstance(value, (list, tuple)) and is_colormap(value)


def to_hex(color: Any) -> str | None:
    try:
        return mcolors.to_hex(color, keep_alpha=False)
    except (ValueError, TypeError):
        return None


# ---- applying update_layer's arguments --------------------------------------------------

def property_changes(layer: Layer, changes: dict[str, Any]) -> list[tuple[str, Any, Any]]:
    """
    ``update_layer``'s arguments as ``(property, value, by)`` updates for ``layer``, where
    ``KEEP`` leaves a part as it is. Raises ValueError for an argument the layer type does
    not have (a line has no ``size``), naming the ones it does.
    """
    from mapso.map.layers.layer import KEEP

    unknown = set(changes) - STYLE_ARGS
    if unknown:
        raise ValueError(f"update_layer: unknown argument(s) {sorted(unknown)}; "
                         f"expected some of {sorted(STYLE_ARGS)}")
    out: list[tuple[str, Any, Any]] = []
    specs = {s.arg: s for s in size_specs(layer)}
    allowed = {"visible", "opacity", "color", "colormap"}
    if not isinstance(layer, HeatmapLayer):
        allowed.add("color_by")
    if isinstance(layer, TextLayer):
        allowed.add("text_by")
    if fades_opacity(layer):
        allowed.add("opacity_by")
    allowed |= set(specs) | {f"{s.arg}_by" for s in specs.values() if s.by}
    wrong = set(changes) - allowed
    if wrong:
        raise ValueError(f"update_layer: a {layer.maplibre_layer_name} layer has no "
                         f"{sorted(wrong)}; it takes {sorted(allowed)}")

    if "opacity" in changes or "opacity_by" in changes:
        out.append(("opacity", float(changes["opacity"]) if "opacity" in changes else KEEP,
                    changes.get("opacity_by", KEEP)))
    if {"color", "colormap", "color_by"} & set(changes):
        out.append(("color", *_color_change(layer, changes)))
    if "text_by" in changes:
        out.append(("field", KEEP, changes["text_by"]))
    for spec in specs.values():
        value = changes.get(spec.arg, KEEP)
        by = changes.get(f"{spec.arg}_by", KEEP)
        if value is not KEEP or by is not KEEP:
            out.append((spec.prop, KEEP if value is KEEP else float(value), by))
    return out


def _color_change(layer: Layer, changes: dict[str, Any]) -> tuple[Any, Any]:
    """The colour property's (value, by) for a mix of color / colormap / color_by.

    - ``color_by=<column>`` grades by the column with ``colormap`` (or the layer's current
      colormap, or the last one it had, or the default);
    - ``color_by=None`` or a solid ``color`` alone makes it one colour: ``color``, the last
      solid colour the layer had, or the first colour of its colormap;
    - ``colormap`` alone swaps the palette and keeps what it grades by.

    The layer remembers its last colormap and solid colour, so switching between graded
    and solid in a control comes back to what was there.
    """
    from mapso.map.layers.layer import KEEP

    prop = layer.properties["color"]
    current = prop["value"]
    if is_blend(current):
        layer._last_blend = [to_hex(c) for c in current]
    elif is_colormap(current):
        layer._last_colormap = current
    elif to_hex(current) is not None:
        layer._last_solid = to_hex(current)
    if prop["by"] is not None:
        layer._last_color_by = prop["by"]

    colormap = changes.get("colormap")
    if colormap is not None and not is_colormap(colormap):
        raise ValueError(f"update_layer: {colormap!r} is neither a colormap name nor a "
                         "blend (a list of two or more colours); pass a solid colour as color=")
    if is_blend(colormap):
        colormap = [to_hex(c) for c in colormap]
    color = changes.get("color")
    if color is not None and to_hex(color) is None:
        raise ValueError(f"update_layer: {color!r} is not a colour")

    if isinstance(layer, HeatmapLayer):  # a heatmap is always shaded by density
        return (colormap or KEEP), KEEP

    graded_by = changes.get("color_by", KEEP)
    if graded_by is KEEP and color is not None:
        graded_by = None  # a solid colour alone replaces a graded one
    if graded_by is None:
        solid = color or getattr(layer, "_last_solid", None)
        if solid is None:
            palette = colormap_colors(current) or colormap_colors(COLORMAPS[0])
            solid = palette[0]
        return to_hex(solid), None
    palette = colormap or (current if is_colormap(current) else None) \
        or getattr(layer, "_last_colormap", None) or COLORMAPS[0]
    return palette, graded_by


# ---- what a layer control shows ---------------------------------------------------------

def column_options(map: Map, source_name: str) -> dict[str, list[dict]]:
    """The columns a layer on this source can be styled by: ``color`` (categorical with
    scanned values, or numeric with a scanned range), ``numeric`` (sizes) and ``any``
    (text labels). Internal bookkeeping columns are left out; the aggregation count is
    offered as "feature count"."""
    source = map.sources[source_name]
    hidden = map._TOOLTIP_HIDDEN_COLUMNS
    out: dict[str, list[dict]] = {"color": [], "numeric": [], "any": []}
    for name, col in source.columns.items():
        if name in hidden or name.endswith("_sum"):
            continue
        option = {"value": name, "label": "feature count" if name == FEATURE_COUNT else name}
        out["any"].append(option)
        dtype = str(col.get("data_type", "")).split("(")[0]
        numeric = (dtype in DUCKDB_NUMERIC_TYPES and col.get("min") is not None
                   and col.get("max") is not None)
        if numeric:
            out["numeric"].append(option)
        categorical = dtype == "VARCHAR" and "distinct_values" in col and "colormap" in col
        if categorical or (numeric and "normalize_mapping" in col):
            out["color"].append(option)
    return out


def _keep_option(options: list[dict], column, source) -> None:
    """Offer a column a layer already uses although the source's stats don't list it -
    a dynamic source's stats follow its current data, and an empty (or one-row) frame
    lists fewer columns: the control would otherwise show the layer as not graded."""
    if column is not None and column not in source.columns \
            and column not in {o["value"] for o in options}:
        options.append({"value": column, "label": column})


def layer_state(map: Map, source_name: str, layer: Layer) -> dict:
    """One layer as the control shows it (plain JSON)."""
    columns = column_options(map, source_name)
    color = layer.properties["color"]
    ramp_only = isinstance(layer, HeatmapLayer)
    source = map.sources[source_name]
    if not ramp_only and is_colormap(color["value"]):
        _keep_option(columns["color"], color["by"], source)
    if isinstance(layer, TextLayer):
        _keep_option(columns["any"], layer.properties["field"]["by"], source)
    fades = fades_opacity(layer)
    if fades:
        _keep_option(columns["numeric"], layer.properties["opacity"]["by"], source)
    by_values = {o["value"] for o in columns["color"]}
    graded_by = color["by"] if (not ramp_only and color["by"] in by_values) else None
    value = color["value"]
    if is_blend(value):
        blend = [to_hex(c) for c in value]
        palette = getattr(layer, "_last_colormap", None) or COLORMAPS[0]
    else:
        palette = value if is_colormap(value) else (
            getattr(layer, "_last_colormap", None) or COLORMAPS[0])
        blend = getattr(layer, "_last_blend", None) or default_blend(palette)
    if is_colormap(value):
        colormap = blend if is_blend(value) else value
        solid = getattr(layer, "_last_solid", None) or colormap_colors(value)[0]
    else:
        colormap = palette
        solid = to_hex(value) or colormap_colors(colormap)[0]
    # the column a control grades by when it switches from one colour back to a ramp
    last_by = graded_by or getattr(layer, "_last_color_by", None)
    if last_by not in by_values:
        last_by = next(iter(o["value"] for o in columns["color"]), None)

    sizes = []
    for spec in size_specs(layer):
        prop = layer.properties[spec.prop]
        current = float(prop["value"]) if prop["value"] is not None else spec.min
        entry = {
            "arg": spec.arg, "label": spec.label, "value": current,
            "min": spec.min, "max": max(spec.max, current), "step": spec.step,
        }
        if spec.by:
            numeric = {o["value"] for o in columns["numeric"]}
            entry["by"] = prop["by"] if prop["by"] in numeric else None
            entry["by_options"] = columns["numeric"]
        sizes.append(entry)

    layer_type = layer_type_of(layer)
    auto_names = {f"{source_name}_{t}_layer" for t in LAYER_TYPE_LABELS}
    types = layer_types_for(map.sources[source_name])
    if layer_type not in types:
        types.append(layer_type)
    state = {
        "id": layer.name,
        "source": source_name,
        "type": layer_type,
        "type_options": [{"value": t, "label": LAYER_TYPE_LABELS[t]} for t in types],
        # an auto-named layer ("quakes_circle_layer") shows as its source
        "label": source_name if layer.name in auto_names else layer.name,
        "visible": bool(layer.visible),
        "color": {
            "ramp_only": ramp_only,
            "by": graded_by,
            "by_options": [] if ramp_only else columns["color"],
            # a palette NAME or a blend (a list of colours): what the layer is drawn with
            "colormap": colormap,
            # what each kind of colouring would come back to: the last palette name and
            # blend the layer had, its last solid colour, the last column it was graded by
            "palette": palette,
            "blend": blend,
            "solid": solid,
            "last_by": None if ramp_only else last_by,
        },
        "opacity": float(layer.properties["opacity"]["value"]),
        "sizes": sizes,
    }
    if fades:  # the column the opacity fades by (None: a fixed opacity)
        by = layer.properties["opacity"]["by"]
        state["opacity_by"] = by if by in {o["value"] for o in columns["numeric"]} else None
        state["opacity_by_options"] = columns["numeric"]
    if isinstance(layer, TextLayer):
        field = layer.properties["field"]["by"]
        state["text_by"] = field if field in {o["value"] for o in columns["any"]} else None
        state["text_options"] = columns["any"]
    return state


def layers_state(map: Map) -> list[dict]:
    """Every layer on the map, in drawing order (the widget's, once there is one)."""
    states = [layer_state(map, source_name, layer)
              for source_name, layers in map.layers.items()
              for layer in layers.values()]
    order = list(getattr(getattr(map, "m", None), "_layers", None) or [])
    rank = {layer_id: i for i, layer_id in enumerate(order)}
    return sorted(states, key=lambda s: rank.get(s["id"], len(rank)))


def colormap_swatches(map: Map) -> list[dict]:
    """The colormaps a control offers - the map-safe defaults, plus any other one a layer
    uses - each with sampled colours for its swatch."""
    names = list(COLORMAPS)
    for layers in map.layers.values():
        for layer in layers.values():
            value = layer.properties["color"]["value"]
            if isinstance(value, str) and is_colormap(value) and value not in names:
                names.append(value)
    return [{"name": n, "colors": list(colormap_colors(n))} for n in names]
