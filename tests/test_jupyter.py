"""JupyterMap: a displayable map with selection callbacks, self-refreshing selection
outputs and a map + controls layout. The browser side is checked by
scripts/check_jupyter.py (a real JupyterLab); these drive the same paths through
_handle_update, as the widget does."""
import pytest

pytest.importorskip("ipywidgets")

from mapso.ui.jupyter import JupyterMap  # noqa: E402
from testutil import SEA_POLY  # noqa: E402

VIEW = {"zoom": 3, "bounds": {"_sw": {"lng": 90, "lat": -10}, "_ne": {"lng": 130, "lat": 20}}}
OTHER_VIEW = {"zoom": 3, "bounds": {"_sw": {"lng": -20, "lat": 35}, "_ne": {"lng": 30, "lat": 60}}}


@pytest.fixture
def m(countries_df):
    m = JupyterMap()
    m.add_data("countries", countries_df, selected_by=["bounds", "polygon", "click"])
    m.add_circle_layer("countries")
    m.add_filter("countries", "longitude")
    return m


def _view(m, view):
    m._handle_update({"type": "change", "name": "view_state", "new": view})


def _draw(m, pid, geometry=SEA_POLY):
    m._handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": pid, "geometry": geometry}]})


def test_widget_is_live_and_displayable(m):
    # the widget exists from the start and carries the layer; show() is always the same one
    assert m.show() is m.m is m.show()
    assert any(layer["id"] == "countries_circle_layer" for layer in m.m.snapshot()["layers"])
    bundle = m._repr_mimebundle_()
    assert "application/vnd.jupyter.widget-view+json" in (
        bundle[0] if isinstance(bundle, tuple) else bundle)
    assert m.theme_pair is not None  # theme="auto": the basemap follows JupyterLab's theme


def test_on_selection_fires_only_when_the_selection_changes(m):
    viewport, polygons = [], []
    m.on_selection("countries", lambda rel: viewport.append(len(rel.pl())), mode="viewport")
    m.on_selection("countries", lambda rel: polygons.append(len(rel.pl())), mode="polygons")
    assert len(viewport) == 1 and polygons == [0]  # run_now, before any polygon

    _view(m, VIEW)
    _view(m, VIEW)  # the same view again: nothing changed
    assert len(viewport) == 2
    assert polygons == [0]  # a pan does not change a polygon selection

    _draw(m, "p1")
    assert len(polygons) == 2 and polygons[-1] > 0
    assert len(viewport) == 2

    # a filter change re-runs both
    m._update_filter_property("countries", "countries_longitude_range",
                              {"range_lower": 0.0, "range_upper": 1.0})
    assert len(viewport) == 3 and len(polygons) == 3
    assert polygons[-1] == 0  # no country label point at longitude 0..1 in SE Asia


def test_on_selection_click_and_unregister(m):
    clicks = []
    remove = m.on_selection("countries", lambda rel: clicks.append(rel.pl()), mode="click",
                            run_now=False)
    _view(m, VIEW)
    assert clicks == []  # a view change does not move the click
    m._handle_update({"type": "change", "name": "clicked", "new": {"lng": 101.98, "lat": 4.21}})
    assert len(clicks) == 1
    remove()
    m._handle_update({"type": "change", "name": "clicked", "new": {"lng": 2.0, "lat": 46.0}})
    assert len(clicks) == 1


def test_on_selection_follows_a_mode_control(m):
    seen = []
    mode = m.selection_mode_control("countries", value="viewport")
    m.on_selection("countries", lambda rel: seen.append(len(rel.pl())), mode=mode)
    _view(m, VIEW)
    n = len(seen)
    mode.value = "polygons"
    assert len(seen) == n + 1 and seen[-1] == 0  # switched: nothing drawn yet


def test_on_selection_rejects_a_bad_mode(m, countries_df):
    with pytest.raises(ValueError):
        m.on_selection("countries", print, mode="lasso")
    m.add_data("only_bounds", countries_df, selected_by=["bounds"])
    with pytest.raises(ValueError):
        m.on_selection("only_bounds", print, mode="click")


def _text(out):
    return "".join(
        o.get("text", "") + o.get("data", {}).get("text/plain", "") for o in out.outputs)


def test_selection_output_kinds(m):
    # outside a kernel the Output widget can't capture, so check what reaches it via render
    shown = {}
    for kind in ("viewport", "bounds", "polygons", "selected_polygons", "click"):
        m.selection_output("countries", kind,
                           render=lambda rel, k=kind: shown.__setitem__(k, len(rel.pl())))
    assert shown == {"viewport": shown["viewport"], "bounds": shown["bounds"],
                     "polygons": 0, "selected_polygons": 0, "click": 0}
    _draw(m, "p1")
    assert shown["polygons"] > 0 and shown["selected_polygons"] > 0  # created = selected
    m._handle_update({"type": "change", "name": "draw_features_selected", "new": []})
    assert shown["selected_polygons"] == 0 and shown["polygons"] > 0
    with pytest.raises(ValueError):
        m.selection_output("countries", "lasso")


def test_layout_puts_the_controls_beside_the_map(m):
    from ipywidgets import HBox, VBox

    box = m.layout()
    assert isinstance(box, HBox) and box.children[0] is m.m
    sidebar = box.children[1]
    assert list(sidebar.children) == [*m.controls().values(), m.layer_control()]

    out = m.selection_output("countries", "viewport")
    box = m.layout(sidebar=[m.layer_control()], below=[out])
    assert isinstance(box, VBox) and box.children[1] is out


def test_selection_output_rerun_reuses_the_output(m):
    calls = []

    def table(rel):  # the same function, "re-defined" by a re-run cell
        calls.append("first")

    out = m.selection_output("countries", "viewport", render=table)
    n_callbacks = len(m._update_callbacks)

    def table(rel):  # noqa: F811
        calls.append("second")

    assert m.selection_output("countries", "viewport", render=table) is out
    assert len(m._update_callbacks) == n_callbacks  # nothing stacked up
    assert calls == ["first", "second"]  # re-shown with the new render
    _view(m, VIEW)
    assert calls[-1] == "second" and calls.count("second") == 2
