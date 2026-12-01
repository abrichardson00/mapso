"""
The default palettes have to work on a map: no colour close to white or black, since a
class drawn in one vanishes into the basemap (black on the default dark-matter style,
white on positron). helpers.colormap_is_map_safe is the rule; config.COLORMAPS must pass it.
"""
import pytest

from mapso import synthetic
from mapso.map import Map
from mapso.map.config import COLORMAP_LIGHTNESS_RANGE, COLORMAPS, MISSING_VALUE_COLOR
from mapso.map.helpers import colormap_is_map_safe, colormap_lightness_range


@pytest.mark.parametrize("name", COLORMAPS)
def test_every_default_colormap_is_map_safe(name):
    lo, hi = colormap_lightness_range(name)
    assert COLORMAP_LIGHTNESS_RANGE[0] <= lo <= hi <= COLORMAP_LIGHTNESS_RANGE[1], (name, lo, hi)
    assert colormap_is_map_safe(name)


def test_check_rejects_palettes_ending_in_black_or_white():
    assert not colormap_is_map_safe("Amethyst")   # ends in #000000
    assert not colormap_is_map_safe("Anemone")    # has #F1F4EE
    assert colormap_lightness_range("Amethyst")[0] == pytest.approx(0.0)


def test_unmatched_category_colour_is_not_black():
    df = synthetic.clustered_points(n=200, clusters=3)
    m = Map()
    m.add_data("pts", df)
    layer = m.add_circle_layer("pts", color_by="category")
    expr = layer.make_maplibre_color_property(COLORMAPS[0], "category")
    assert expr[0] == "match"
    assert expr[-1] == MISSING_VALUE_COLOR
    assert MISSING_VALUE_COLOR.lower() not in ("#000000", "#ffffff")


def test_numeric_colour_has_a_fallback_for_missing_values():
    # Overture buildings: most rows have no height, so most aggregated bins have a NULL
    # mean. The legacy {property, stops} form left those to MapLibre's default (black).
    import polars as pl
    df = pl.DataFrame({
        "lon": [0.0, 1.0, 2.0, 3.0, 4.0], "lat": [0.0, 1.0, 2.0, 3.0, 4.0],
        "height": [1.0, None, 3.0, None, 10.0],
    })
    m = Map()
    m.add_data("b", df)
    layer = m.add_circle_layer("b", color_by="height")
    expr = layer.make_maplibre_color_property(COLORMAPS[0], "height")
    assert expr[0] == "case" and expr[-1] == MISSING_VALUE_COLOR
    assert expr[1] == ["==", ["typeof", ["get", "height"]], "number"]
    interp = expr[2]
    assert interp[:3] == ["interpolate", ["linear"], ["get", "height"]]
    inputs = interp[3::2]
    assert inputs == sorted(inputs) and len(set(inputs)) == len(inputs)  # strictly ascending
    assert all(c.startswith("#") for c in interp[4::2])


def test_default_colormap_is_the_first_default():
    df = synthetic.clustered_points(n=200, clusters=3)
    m = Map()
    m.add_data("pts", df)
    layer = m.add_circle_layer("pts")
    assert layer.properties["color"]["value"] == COLORMAPS[0]
