"""Restyling layers after they are added: Map.update_layer, the synced layer control (a
view's edit restyles the map in every view, and the control's state follows the map), and
the hover tooltip's theme (Map(tooltip_style=...))."""

import polars as pl
import pytest

from mapso import synthetic
from mapso.map import Map
from mapso.map.config import COLORMAPS
from mapso.simplification import NoSimplification
from mapso.widget.controls import LayerControl
from mapso.widget.widget import tooltip_css


def _capture(widget):
    sent = []
    widget.send = lambda content, buffers=None: sent.append(content)
    return sent


def _paint(m, layer_name):
    return m.m._layers[layer_name]["paint"]


@pytest.fixture
def m():
    m = Map(render="geojson")
    m.add_data("pts", synthetic.clustered_points(n=300), simplification=NoSimplification())
    m.add_data("ln", synthetic.lines(n=30), simplification=NoSimplification())
    m.add_circle_layer("pts", colormap="Tiepolo", color_by="value", size=4, size_by="value")
    m.add_line_layer("ln", color="#336699", width=2)
    m.add_heatmap_layer("pts", colormap="Hokusai1")
    m.show()
    return m


def _layer(m, name):
    return m._find_layer(name)[1]


# ---- update_layer ----------------------------------------------------------------------

def test_update_layer_restyles_the_widget(m):
    sent = _capture(m.m)
    m.update_layer("pts_circle_layer", opacity=0.25, size=7)
    paint = _paint(m, "pts_circle_layer")
    assert paint["circle-opacity"] == 0.25
    assert _layer(m, "pts_circle_layer").properties["radius"]["value"] == 7
    assert {msg["op"] for msg in sent} == {"setPaintProperty"}


def test_by_none_clears_a_graded_size_and_keep_leaves_it(m):
    layer = _layer(m, "pts_circle_layer")
    m.update_layer("pts_circle_layer", size=5)  # size_by not passed: kept
    assert layer.properties["radius"]["by"] == "value"
    m.update_layer("pts_circle_layer", size_by=None)
    assert layer.properties["radius"]["by"] is None
    radius = _paint(m, "pts_circle_layer")["circle-radius"]
    assert ["get", "value"] not in radius[4:]  # the zoom scaling of a fixed 5, no column


def test_opacity_by_fades_a_layer_by_a_column(m):
    m.update_layer("pts_circle_layer", opacity=0.5, opacity_by="value")
    stats = m.sources["pts"].columns["value"]
    lo, hi = float(stats["min"]), float(stats["max"])
    fade = _paint(m, "pts_circle_layer")["circle-opacity"]
    assert fade[2:] == [["get", "value"], lo, pytest.approx(0.05), hi, 0.5]
    # eases in: halfway along the column, a quarter of the way up
    kind, base = fade[1]
    assert kind == "exponential"
    assert (base ** ((hi - lo) / 2) - 1) / (base ** (hi - lo) - 1) == pytest.approx(0.25)
    m.update_layer("pts_circle_layer", opacity=0.8)  # opacity_by not passed: kept
    assert _paint(m, "pts_circle_layer")["circle-opacity"][-1] == 0.8
    m.update_layer("pts_circle_layer", opacity_by=None)
    assert _paint(m, "pts_circle_layer")["circle-opacity"] == 0.8
    with pytest.raises(ValueError, match="opacity_by"):  # not data-driven in MapLibre
        m.update_layer("pts_heatmap_layer", opacity_by="value")


def test_control_shows_and_edits_the_fade(m):
    control = m.layer_control()
    state = {layer["id"]: layer for layer in control.layers}
    assert state["pts_circle_layer"]["opacity_by"] is None
    assert "value" in {o["value"] for o in state["pts_circle_layer"]["opacity_by_options"]}
    assert "opacity_by" not in state["pts_heatmap_layer"]  # not data-driven in MapLibre
    m._on_layer_edit("pts_circle_layer", {"opacity_by": "value"})  # a view's "faded by"
    state = {layer["id"]: layer for layer in control.layers}
    assert state["pts_circle_layer"]["opacity_by"] == "value"
    assert _paint(m, "pts_circle_layer")["circle-opacity"][0] == "interpolate"


def test_add_line_layer_with_opacity_by():
    m = Map(render="geojson")
    m.add_data("ln", synthetic.lines(n=30), simplification=NoSimplification())
    numeric = next(c for c, v in m.sources["ln"].columns.items()
                   if isinstance(v.get("min"), (int, float)) and v["max"] != v["min"])
    m.add_line_layer("ln", color="#14a89c", opacity=0.4, opacity_by=numeric)
    m.show()
    assert _paint(m, "ln_line_layer")["line-opacity"][2] == ["get", numeric]


def test_colour_switches_between_graded_and_solid_and_back(m):
    layer = _layer(m, "pts_circle_layer")
    m.update_layer("pts_circle_layer", color="#ff0000")
    assert (layer.properties["color"]["value"], layer.properties["color"]["by"]) == ("#ff0000", None)
    assert _paint(m, "pts_circle_layer")["circle-color"] == "#ff0000"
    # back to graded: the palette it had before comes back
    m.update_layer("pts_circle_layer", color_by="category")
    assert (layer.properties["color"]["value"], layer.properties["color"]["by"]) == ("Tiepolo", "category")
    assert _paint(m, "pts_circle_layer")["circle-color"][0] == "match"
    # and solid again: the last solid colour comes back
    m.update_layer("pts_circle_layer", color_by=None)
    assert layer.properties["color"]["value"] == "#ff0000"
    # a palette alone keeps what it grades by
    m.update_layer("pts_circle_layer", color_by="value", colormap="Derain")
    m.update_layer("pts_circle_layer", colormap="Nizami")
    assert (layer.properties["color"]["value"], layer.properties["color"]["by"]) == ("Nizami", "value")


def test_a_blend_of_two_colours_grades_like_a_palette(m):
    layer = _layer(m, "pts_circle_layer")
    m.update_layer("pts_circle_layer", colormap=["#00796b", "orange"])
    # stored as hex, still graded by the same column, drawn as a ramp between the two
    assert (layer.properties["color"]["value"], layer.properties["color"]["by"]) == (
        ["#00796b", "#ffa500"], "value")
    stops = _paint(m, "pts_circle_layer")["circle-color"][2][3:]
    assert stops[1] == "#00796b" and stops[-1] == "#ffa500"
    # a palette name brings the ramp back; the blend is remembered for the control
    m.update_layer("pts_circle_layer", colormap="Derain")
    circle = next(s for s in m.layer_control().layers if s["id"] == "pts_circle_layer")
    assert circle["color"]["colormap"] == "Derain"
    assert circle["color"]["blend"] == ["#00796b", "#ffa500"]
    # a heatmap takes a blend over density too
    m.update_layer("pts_heatmap_layer", colormap=["#2f7ed8", "#c2185b"])
    assert _paint(m, "pts_heatmap_layer")["heatmap-color"][0] == "interpolate"
    with pytest.raises(ValueError, match="blend"):
        m.update_layer("pts_circle_layer", colormap=["#00796b"])  # one colour is no blend


def test_control_state_says_what_each_colouring_comes_back_to(m):
    circle = next(s for s in m.layer_control().layers if s["id"] == "pts_circle_layer")
    assert circle["color"]["palette"] == "Tiepolo" and circle["color"]["last_by"] == "value"
    assert len(circle["color"]["blend"]) == 2  # a default blend before the layer had one
    m.update_layer("pts_circle_layer", color_by=None)
    circle = next(s for s in m.layer_control().layers if s["id"] == "pts_circle_layer")
    # one colour now; switching back to a ramp grades by the column it had
    assert circle["color"]["by"] is None and circle["color"]["last_by"] == "value"
    # blends are not offered as palettes (the control has its own blend editor)
    m.update_layer("pts_circle_layer", color_by="value", colormap=["#111111", "#eeeeee"])
    assert all(isinstance(c["name"], str) for c in m.layer_control().colormaps)


def test_wrong_arguments_raise_and_change_nothing(m):
    layer = _layer(m, "ln_line_layer")
    before = {k: dict(v) for k, v in layer.properties.items()}
    with pytest.raises(ValueError, match="width"):
        m.update_layer("ln_line_layer", size=3, opacity=0.1)  # a line has width, not size
    with pytest.raises(ValueError, match="colormap"):
        m.update_layer("ln_line_layer", colormap="not-a-palette")
    with pytest.raises(KeyError):
        m.update_layer("nope", opacity=0.5)
    assert {k: dict(v) for k, v in layer.properties.items()} == before


def test_visibility_is_kept_through_a_widget_rebuild(m):
    m.update_layer("ln_line_layer", visible=False)
    assert m.m._layers["ln_line_layer"]["layout"]["visibility"] == "none"
    rebuilt = m.show()  # a fresh widget from the layers' state
    assert rebuilt._layers["ln_line_layer"]["layout"]["visibility"] == "none"


def test_graded_sizes_are_valid_for_a_column_below_one():
    # the stop count used to be min(max, 10): a column whose max is below 1 got NO stops
    df = synthetic.clustered_points(n=200).with_columns((pl.col("value") / 1000).alias("small"))
    m = Map(render="geojson")
    m.add_data("pts", df, simplification=NoSimplification())
    radius = m.add_circle_layer("pts", size=3, size_by="small").to_maplibre().paint["circle-radius"]
    graded = radius[4][2]  # the zoom interpolation's first output: ["*", 1.0, <graded>]
    assert graded[:3] == ["interpolate", ["linear"], ["get", "small"]] and len(graded[3:]) == 20


# ---- the layer control -----------------------------------------------------------------

def test_control_shows_every_layer_with_its_options(m):
    control = m.layer_control()
    assert isinstance(control, LayerControl) and m.layer_control() is control  # built once
    by_id = {layer["id"]: layer for layer in control.layers}
    assert list(by_id) == ["pts_circle_layer", "pts_heatmap_layer", "ln_line_layer"]
    circle = by_id["pts_circle_layer"]
    assert circle["color"]["by"] == "value" and circle["color"]["colormap"] == "Tiepolo"
    colour_columns = {o["value"] for o in circle["color"]["by_options"]}
    assert {"category", "value"} <= colour_columns and "geom_type" not in colour_columns
    assert [s["arg"] for s in circle["sizes"]] == ["size"] and circle["sizes"][0]["by"] == "value"
    line = by_id["ln_line_layer"]
    assert line["color"]["by"] is None and line["color"]["solid"] == "#336699"
    heat = by_id["pts_heatmap_layer"]
    assert heat["color"]["ramp_only"] and [s["arg"] for s in heat["sizes"]] == ["size", "weight"]
    names = [c["name"] for c in control.colormaps]
    assert names[: len(COLORMAPS)] == COLORMAPS and all(len(c["colors"]) > 1 for c in control.colormaps)


def test_a_view_edit_restyles_the_map_and_reaches_every_view(m):
    control = m.layer_control()
    map_ops = _capture(m.m)
    control._on_frontend_msg(control, {"type": "edit", "layer": "ln_line_layer",
                                       "changes": {"width": 6, "color": "#00ff00"}}, [])
    assert _paint(m, "ln_line_layer")["line-width"] == 6
    assert {"setPaintProperty"} == {msg["op"] for msg in map_ops}
    line = next(layer for layer in control.layers if layer["id"] == "ln_line_layer")
    assert line["sizes"][0]["value"] == 6 and line["color"]["solid"] == "#00ff00"


def test_update_layer_from_code_moves_the_control(m):
    control = m.layer_control()
    m.update_layer("pts_circle_layer", visible=False, opacity=0.9)
    circle = control.layers[0]
    assert circle["visible"] is False and circle["opacity"] == 0.9


def test_a_refused_edit_resends_the_map_state(m):
    control = m.layer_control()
    resent = []
    control.send_state = lambda key=None: resent.append(key)
    before = list(control.layers)
    control._on_frontend_msg(control, {"type": "edit", "layer": "ln_line_layer",
                                       "changes": {"size": 3}}, [])
    assert resent == ["layers"] and control.layers == before


def test_a_layer_added_later_appears_in_the_control(m):
    control = m.layer_control()
    m.add_text_layer("pts", text_by="category", size=12)
    text = next(layer for layer in control.layers if layer["id"] == "pts_text_layer")
    assert text["type"] == "text" and text["text_by"] == "category"
    assert any(o["value"] == "region" for o in text["text_options"])


def test_marimo_layer_control_is_one_element():
    from mapso.ui.marimo import MarimoMap, SyncedElement, layer_options

    m = MarimoMap(render="geojson")
    m.add_data("pts", synthetic.clustered_points(n=100), simplification=NoSimplification())
    m.add_circle_layer("pts")
    element = m.layer_control()
    assert isinstance(element, SyncedElement) and layer_options(m) is element
    assert element.value[0]["id"] == "pts_circle_layer"


# ---- tooltips ----------------------------------------------------------------------------

def test_default_tooltip_is_a_themeable_table(m):
    tpl = m._tooltip_template(_layer(m, "pts_circle_layer"))
    assert tpl.startswith('<table class="mapso-tt">')
    assert "<th>features</th><td>{{ n_geoms_aggregated }}</td>" in tpl


def test_tooltip_style_becomes_css_variables():
    css = tooltip_css({"background": "var(--brand-bg, #fff)", "font_size": 13,
                       "--extra": "1", "max-width": "20rem"})
    assert css == (".mapso-tooltip { --mapso-tooltip-bg: var(--brand-bg, #fff); "
                   "--mapso-tooltip-font-size: 13px; --extra: 1; --mapso-tooltip-max-width: 20rem; }")
    assert tooltip_css(".mapso-tooltip th { color: red }") == ".mapso-tooltip th { color: red }"
    assert tooltip_css(None) == ""
    with pytest.raises(ValueError, match="backgroud"):
        tooltip_css({"backgroud": "red"})


def test_tooltip_style_reaches_the_widget_and_can_change():
    with pytest.raises(ValueError):
        Map(tooltip_style={"nope": 1})  # fails when the map is made, not when shown
    m = Map(tooltip_style={"color": "red"})
    widget = m.show()
    assert widget.tooltip_css == ".mapso-tooltip { --mapso-tooltip-fg: red; }"
    m.set_tooltip_style({"background": "black"})
    assert widget.tooltip_css == ".mapso-tooltip { --mapso-tooltip-bg: black; }"


# ---- switching a layer's type --------------------------------------------------------------

def test_switching_type_swaps_the_maplibre_layer_in_place(m):
    order = list(m.m._layers)
    sent = _capture(m.m)
    layer = m.set_layer_type("pts_circle_layer", "heatmap")
    assert type(layer).__name__ == "HeatmapLayer" and m.layers["pts"]["pts_circle_layer"] is layer
    ops = [msg["op"] for msg in sent]
    assert ops[:2] == ["removeLayer", "addSource"] and "addLayer" in ops
    add = next(msg for msg in sent if msg["op"] == "addLayer")
    assert add["args"][0]["type"] == "heatmap" and add["args"][1] == order[1]  # same place
    assert list(m.m._layers) == order  # the snapshot keeps the drawing order
    assert "removeTooltip" in ops and "pts_circle_layer" not in m.m._tooltips  # a heatmap has none
    # the palette came along; heatmaps colour by density
    assert layer.properties["color"]["value"] == "Tiepolo"


def test_switching_back_restores_that_types_style(m):
    m.update_layer("pts_circle_layer", size=9, colormap="Derain")
    m.set_layer_type("pts_circle_layer", "heatmap")
    m.update_layer("pts_circle_layer", opacity=0.3)  # the heatmap's own style
    circle = m.set_layer_type("pts_circle_layer", "circle")
    assert circle.properties["radius"]["value"] == 9
    assert (circle.properties["color"]["value"], circle.properties["color"]["by"]) == ("Derain", "value")
    assert "pts_circle_layer" in m.m._tooltips  # the tooltip comes back with the circles
    heat = m.set_layer_type("pts_circle_layer", "heatmap")
    assert heat.properties["opacity"]["value"] == 0.3


def test_a_new_type_starts_from_the_current_look(m):
    m.update_layer("ln_line_layer", opacity=0.55, visible=False)
    circles = m.set_layer_type("ln_line_layer", "circle")
    assert circles.properties["opacity"]["value"] == 0.55 and circles.visible is False
    assert circles.properties["color"]["value"] == "#336699"
    assert m.m._layers["ln_line_layer"]["layout"]["visibility"] == "none"


def test_control_offers_the_types_that_suit_the_geometry(m):
    control = m.layer_control()
    by_id = {layer["id"]: layer for layer in control.layers}
    points = [o["value"] for o in by_id["pts_circle_layer"]["type_options"]]
    lines = [o["value"] for o in by_id["ln_line_layer"]["type_options"]]
    assert points == ["circle", "heatmap", "text"]
    assert lines == ["circle", "heatmap", "text", "line"]
    assert by_id["pts_circle_layer"]["label"] == "pts"  # an auto name shows as its source


def test_a_view_switches_the_type(m):
    control = m.layer_control()
    control._on_frontend_msg(control, {"type": "edit", "layer": "pts_circle_layer",
                                       "changes": {"type": "text", "text_by": "category"}}, [])
    state = next(layer for layer in control.layers if layer["id"] == "pts_circle_layer")
    assert state["type"] == "text" and state["text_by"] == "category"
    assert m.m._layers["pts_circle_layer"]["type"] == "symbol"


def test_an_unknown_type_is_refused(m):
    with pytest.raises(ValueError, match="layer type"):
        m.set_layer_type("pts_circle_layer", "hexbin")


# ---- the basemap follows the page --------------------------------------------------------

def test_auto_theme_gives_every_view_a_light_dark_pair():
    from mapso.map.helpers import resolve_theme

    assert resolve_theme("positron") == ("positron", None)
    assert resolve_theme("auto") == ("dark-matter-nolabels", ("voyager-nolabels", "dark-matter-nolabels"))
    assert resolve_theme(("positron", "dark-matter")) == ("dark-matter", ("positron", "dark-matter"))
    with pytest.raises(ValueError):
        resolve_theme(("positron", "nope"))
    widget = Map(theme="auto").show()
    assert set(widget.basemaps) == {"light", "dark"} and "voyager" in widget.basemaps["light"]
    assert Map(theme="positron").show().basemaps == {}  # a fixed basemap


def test_marimo_map_follows_the_page_by_default():
    from mapso.ui.marimo import MarimoMap

    assert "dark-matter-nolabels" in MarimoMap().m.basemaps["dark"]


def test_layer_control_layout():
    from mapso.map import Map

    m = Map(render="geojson")
    control = m.layer_control()
    assert control.layout == "dropdown"  # a picker over one layer's controls
    assert m.layer_control(layout="list") is control and control.layout == "list"
    assert m.layer_control().layout == "list"  # None keeps it
