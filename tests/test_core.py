import logging
import os
import subprocess
import sys
from pathlib import Path

from testutil import EUROPE_POLY, EUROPE_WKT

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src" / "mapso"


def test_core_import_does_not_pull_in_marimo():
    # the base map must be framework-neutral; run in a clean subprocess so other test
    # imports don't mask a leak.
    code = (
        "import sys, map\n"
        "leaked = [m for m in sys.modules if m == 'marimo' or m.startswith('marimo.')]\n"
        "assert not leaked, leaked\n"
    )
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    result = subprocess.run(
        [sys.executable, "-c", code], env=env, cwd=str(REPO_ROOT),
        capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr


def test_map_constructs_without_marimo_and_respects_theme():
    from mapso.map import Map
    assert Map().theme == "dark-matter-nolabels"      # default
    assert Map(theme="positron").theme == "positron"  # carto style name passes through
    assert Map(theme="light").theme == "voyager-nolabels"  # legacy "dark"/"light" alias


def test_adapters_are_map_subclasses():
    from mapso.map import Map
    from mapso.ui.jupyter import JupyterMap
    from mapso.ui.marimo import Map as MarimoAlias
    from mapso.ui.marimo import MarimoMap

    assert issubclass(MarimoMap, Map)
    assert issubclass(JupyterMap, Map)
    assert MarimoAlias is MarimoMap


def test_public_import_paths():
    # what users import: one `Map` per host (mapso.shiny is checked in test_shiny.py,
    # which owns the shinywidgets import)
    import mapso
    import mapso.jupyter
    import mapso.marimo
    from mapso.map import Map
    from mapso.ui.jupyter import JupyterMap
    from mapso.ui.marimo import MarimoMap

    assert mapso.Map is Map
    assert mapso.marimo.Map is MarimoMap
    assert mapso.jupyter.Map is JupyterMap


def _literal_str_options(t):
    """Collect the string members of a ``Literal`` annotation, unwrapping any ``| None``."""
    import typing

    if typing.get_origin(t) is typing.Union:
        out = set()
        for a in typing.get_args(t):
            out |= _literal_str_options(a)
        return out
    if typing.get_origin(t) is typing.Literal:
        return {v for v in typing.get_args(t) if isinstance(v, str)}
    return set()


def test_theme_literal_stays_in_sync_with_maplibre_basemaps():
    # The theme Literal in Map/MarimoMap.__init__ is hand-written so it shows on hover;
    # this guards that it never drifts from the set derived from maplibre's enums.
    import inspect
    import typing

    from mapso.map import Map
    from mapso.map.helpers import BASEMAP_STYLES
    from mapso.ui.marimo import MarimoMap

    for klass in (Map, MarimoMap):
        theme_hint = typing.get_type_hints(klass.__init__)["theme"]
        opts = _literal_str_options(theme_hint) - {"auto"}  # "auto": follow the page
        assert opts == set(BASEMAP_STYLES), (
            f"{klass.__name__}.__init__ theme Literal drifted from maplibre's basemap "
            f"styles (diff: {sorted(opts ^ set(BASEMAP_STYLES))}); update it to match"
        )
        # the default theme must itself be a valid style (None for MarimoMap's auto-follow)
        default = inspect.signature(klass.__init__).parameters["theme"].default
        assert default in set(BASEMAP_STYLES) | {"auto"}


def test_logger_is_silent_by_default():
    from mapso.logs import LOGGER
    # a NullHandler keeps the library quiet unless the app configures logging
    assert any(isinstance(h, logging.NullHandler) for h in LOGGER.handlers)


def test_handle_update_drives_selection_and_fires_callbacks(ports_df):
    from mapso.map import Map

    m = Map()
    m.add_data("ports", ports_df, selected_by=["polygon"])
    m.add_layer("ports", "circle")
    m.current_zoom = 5
    m.bounds_wkt = EUROPE_WKT

    calls = []
    m.on_update(lambda mm: calls.append(1))

    m._handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": EUROPE_POLY}]})
    assert "p1" in m.drawn_polygons
    assert m.selected_polygon_ids == {"p1"}
    assert len(calls) == 1
    assert len(m._get_data_in_polygon("ports", "p1").pl()) > 0

    m._handle_update({"type": "change", "name": "draw_features_deleted", "new": [{"id": "p1"}]})
    assert "p1" not in m.drawn_polygons
    assert "p1" not in m.data_in_drawn_polygons["ports"]
    assert len(calls) == 2
