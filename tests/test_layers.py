import pytest

from mapso.map import Map
from mapso.map.simplification import NoSimplification
from mapso import synthetic


def _map():
    m = Map()
    m.add_data("pts", synthetic.clustered_points(n=300), simplification=NoSimplification())
    m.add_data("polys", synthetic.grid_polygons(nx=5, ny=5), simplification=NoSimplification())
    m.add_data("ln", synthetic.lines(n=30), simplification=NoSimplification())
    return m


def test_add_circle_layer_sets_properties():
    m = _map()
    layer = m.add_circle_layer("pts", colormap="Apricot", color_by="category",
                               opacity=0.7, size=6, size_by="value")
    assert layer.properties["color"]["value"] == "Apricot"
    assert layer.properties["color"]["by"] == "category"
    assert layer.properties["opacity"]["value"] == 0.7
    assert layer.properties["radius"]["value"] == 6
    assert layer.properties["radius"]["by"] == "value"


def test_per_type_layer_specific_props():
    m = _map()
    line = m.add_line_layer("ln", width=3, width_by="value")
    assert (line.properties["width"]["value"], line.properties["width"]["by"]) == (3, "value")
    fe = m.add_fill_extrusion_layer("polys", height=500, height_by="value")
    assert (fe.properties["height"]["value"], fe.properties["height"]["by"]) == (500, "value")
    txt = m.add_text_layer("pts", text_by="category", size=20)
    assert txt.properties["field"]["by"] == "category" and txt.properties["size"]["value"] == 20
    heat = m.add_heatmap_layer("pts", weight_by="value", size=30)
    assert heat.properties["weight"]["by"] == "value" and heat.properties["radius"]["value"] == 30


def test_solid_and_colormap_colors():
    m = _map()
    layer = m.add_fill_layer("polys")
    # a solid colour (hex or named) resolves to a hex literal; a colormap name resolves via the cmap
    assert layer.make_maplibre_color_property("#ff0000", None) == "#ff0000"
    assert layer.make_maplibre_color_property("red", None) == "#ff0000"
    assert layer.make_maplibre_color_property("Apricot", None).startswith("#")


def test_unknown_property_raises():
    m = _map()
    with pytest.raises(ValueError):
        m.add_layer("ln", "line", properties={"radius": {"value": 5}})  # line has no radius


def test_add_layer_still_returns_layer_without_properties():
    m = _map()
    layer = m.add_layer("pts", "circle")
    assert layer is m.layers["pts"][next(iter(m.layers["pts"]))]


def test_default_tooltip_shows_data_columns_not_internals():
    m = _map()
    layer = m.add_circle_layer("pts")
    tpl = m._tooltip_template(layer)
    # real data columns are present ...
    assert "{{ category }}" in tpl and "{{ value }}" in tpl
    # ... and the feature count, but not internal geometry/aggregation bookkeeping
    assert "{{ n_geoms_aggregated }}" in tpl
    for hidden in ("geom", "geom_type", "geom_family", "area", "centroid_lng"):
        assert f"{{{{ {hidden} }}}}" not in tpl


def test_tooltip_config_variants():
    # same-type layers need distinct explicit names (one auto-named layer per type)
    m = _map()
    assert m._tooltip_template(m.add_circle_layer("pts", name="no_tt", tooltip=False)) is None
    only = m._tooltip_template(m.add_circle_layer("pts", name="some_tt", tooltip=["category"]))
    assert "{{ category }}" in only and "{{ value }}" not in only
    custom = m._tooltip_template(m.add_circle_layer("pts", name="custom_tt", tooltip="X: {{ value }}"))
    assert custom == "X: {{ value }}"


def test_add_layer_is_idempotent_and_allows_explicit_names():
    # re-adding the auto-named layer is a no-op (same object back, no _2 duplicate);
    # an explicit layer_name adds a second, same-type layer.
    m = _map()
    l1 = m.add_layer("pts", "circle")
    l2 = m.add_layer("pts", "circle")
    assert l1 is l2
    assert list(m.layers["pts"]) == ["pts_circle_layer"]

    base = m.add_layer("ln", "line")
    second = m.add_layer("ln", "line", layer_name="extra_lines")
    assert second is not base
    assert set(m.layers["ln"]) == {"ln_line_layer", "extra_lines"}
