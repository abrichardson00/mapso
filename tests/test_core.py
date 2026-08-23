import logging
import os
import subprocess
import sys
from pathlib import Path

from testutil import EUROPE_POLY, EUROPE_WKT

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src" / "map_package"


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
    from map_package.map import Map
    assert Map().theme == "dark"
    assert Map(theme="light").theme == "light"


def test_adapters_are_map_subclasses():
    from map_package.map import Map
    from map_package.ui.marimo import MarimoMap, Map as MarimoAlias
    from map_package.ui.jupyter import JupyterMap

    assert issubclass(MarimoMap, Map)
    assert issubclass(JupyterMap, Map)
    assert MarimoAlias is MarimoMap


def test_logger_is_silent_by_default():
    from map_package.logs import LOGGER
    # a NullHandler keeps the library quiet unless the app configures logging
    assert any(isinstance(h, logging.NullHandler) for h in LOGGER.handlers)


def test_handle_update_drives_selection_and_fires_callbacks(ports_df):
    from map_package.map import Map

    m = Map()
    m.add_data("ports", ports_df, selected_by=["polygon"])
    m.add_layer("ports", "circle")
    m.current_zoom = 5
    m.bounds_wkt = EUROPE_WKT

    calls = []
    m.on_update(lambda mm: calls.append(1))

    m.handle_update({"type": "change", "name": "draw_features_created",
                     "new": [{"id": "p1", "geometry": EUROPE_POLY}]})
    assert "p1" in m.drawn_polygons
    assert m.selected_polygon_ids == {"p1"}
    assert len(calls) == 1
    assert len(m.get_data_in_polygon("ports", "p1").pl()) > 0

    m.handle_update({"type": "change", "name": "draw_features_deleted", "new": [{"id": "p1"}]})
    assert "p1" not in m.drawn_polygons
    assert "p1" not in m.data_in_drawn_polygons["ports"]
    assert len(calls) == 2
