"""mapso.ui.shiny: ShinyMap turns map interactions and filter changes into Shiny reactive
values. Skipped unless shiny is installed (it is not a core dependency).

The browser side (shinywidgets' comm carrying the widget, its tiles and the controls) is
checked by scripts/check_shiny.py."""

import pytest

pytest.importorskip("shiny")

from shiny import reactive  # noqa: E402

from mapso import synthetic  # noqa: E402
from mapso.ui.shiny import ShinyMap  # noqa: E402
from mapso.widget import MapWidget  # noqa: E402

EUROPE = {"_sw": {"lng": 0, "lat": 45}, "_ne": {"lng": 10, "lat": 55}}


def _view(m, bounds, zoom=5):
    m._handle_update({"type": "change", "name": "view_state", "new": {"zoom": zoom, "bounds": bounds}})


@pytest.fixture
def m():
    # ShinyMap is constructed outside a Shiny session here, which works as long as
    # shinywidgets is not imported (it refuses widgets built outside a session)
    m = ShinyMap(render="geojson")
    m.add_data("ev", synthetic.uniform_points(n=2000, bbox=(-10, 35, 30, 65)),
               selected_by=["bounds", "polygon"])
    m.add_circle_layer("ev")
    m.add_filter("ev", "value", filter_type="range")
    return m


def test_widget_exists_and_layers_reach_it(m):
    assert isinstance(m.widget, MapWidget) and m.show() is m.widget
    assert "ev_circle_layer" in m.widget._layers
    m.add_circle_layer("ev")  # a re-add is a no-op, not a second layer
    assert list(m.widget._layers) == ["ev_circle_layer"]


def test_interactions_and_filters_tick(m):
    with reactive.isolate():
        i0, f0 = m.interactions(), m.filters_changed()
    _view(m, EUROPE)
    m._update_filter_property("ev", "ev_value_range", {"range_lower": 0.0, "range_upper": 100.0})
    with reactive.isolate():
        assert m.interactions() == i0 + 1
        assert m.filters_changed() == f0 + 1


def test_selection_calc_reruns_on_interaction_and_filter(m):
    runs = []

    @reactive.calc
    def count():
        runs.append(1)
        return m.selection("ev").count("*").fetchone()[0]

    _view(m, EUROPE)
    with reactive.isolate():
        everything = count()
        assert count() == everything and len(runs) == 1  # cached until something changes
    _view(m, {"_sw": {"lng": 0, "lat": 45}, "_ne": {"lng": 5, "lat": 50}})
    with reactive.isolate():
        smaller = count()
    assert len(runs) == 2 and 0 < smaller < everything
    m._update_filter_property("ev", "ev_value_range", {"range_lower": 0.0, "range_upper": 100.0})
    with reactive.isolate():
        assert count() < smaller and len(runs) == 3


def test_public_import_path():
    import mapso.shiny

    assert mapso.shiny.Map is ShinyMap
