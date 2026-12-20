"""mapso.map.colors: matplotlib's colour parsing and colormaps without matplotlib."""

import random

import pytest

from mapso.map import colors
from mapso.map.helpers import resolve_cmap


def test_parsing_and_hex():
    assert colors.to_hex("orange") == "#ffa500"
    assert colors.to_hex("tab:blue") == "#1f77b4"
    assert colors.to_hex("r") == "#ff0000"
    assert colors.to_hex("Red") == "#ff0000"
    assert colors.to_hex("#abc") == "#aabbcc"
    assert colors.to_hex("#aabbcc80", keep_alpha=True) == "#aabbcc80"
    assert colors.to_hex("0.5") == "#808080"
    assert colors.to_hex((0.5, 0.5, 0.5, 0.3), keep_alpha=True) == "#8080804c"
    for bad in ("notacolour", "#12", (2, 0, 0), 5):
        with pytest.raises(ValueError):
            colors.to_rgba(bad)


def test_colormaps_sample_like_matplotlib():
    blend = colors.LinearColormap(["#000000", "#ffffff"])
    assert blend.N == 256 and blend(0.5)[0] == pytest.approx(128 / 255)
    assert blend(-1) == blend(0) and blend(2) == blend(1.0) == (1.0, 1.0, 1.0, 1.0)
    assert blend(float("nan")) == (0.0, 0.0, 0.0, 0.0)
    listed = colors.ListedColormap(["#ff0000", "#00ff00", "#0000ff"])
    assert [colors.to_hex(listed(x)) for x in (0, 0.34, 0.5, 1.0)] == \
        ["#ff0000", "#00ff00", "#00ff00", "#0000ff"]


def test_resolve_cmap():
    assert isinstance(resolve_cmap("Sunset2"), colors.ListedColormap)
    assert isinstance(resolve_cmap(["#00796b", "orange"]), colors.LinearColormap)
    assert resolve_cmap("no such palette") is None and resolve_cmap(["red"]) is None


def test_same_values_as_matplotlib():
    mcolors = pytest.importorskip("matplotlib.colors")  # no longer a dependency
    pypalettes = pytest.importorskip("pypalettes")
    xs = [0, 0.1, 0.33, 0.5, 0.999, 1.0, -0.2, 1.5] + [random.random() for _ in range(200)]
    for name in ("Sunset2", "Acadia", "Alacena", "Antique"):
        ours, theirs = resolve_cmap(name), pypalettes.load_cmap(name)
        assert [colors.to_hex(ours(x)) for x in xs] == [mcolors.to_hex(theirs(x)) for x in xs]
    for blend in (["#00796b", "orange"], ["red", "green", "blue"]):
        ours = colors.LinearColormap(blend)
        theirs = mcolors.LinearSegmentedColormap.from_list("b", [mcolors.to_rgb(c) for c in blend])
        assert [colors.to_hex(ours(x), keep_alpha=True) for x in xs] == \
            [mcolors.to_hex(theirs(x), keep_alpha=True) for x in xs]
    for name in [*mcolors.CSS4_COLORS, *mcolors.TABLEAU_COLORS, *mcolors.BASE_COLORS]:
        assert colors.to_hex(name) == mcolors.to_hex(name)
