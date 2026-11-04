"""DuckDB's memory_limit comes from memory AVAILABLE when the map is created (not DuckDB's
default of 80% of total RAM), so a build spills to disk before the machine runs out."""

import mapso.map.helpers as helpers
from mapso import config
from mapso.map.helpers import duckdb_memory_limit, spatial_duckdb_connect


def test_fraction_of_available(monkeypatch):
    monkeypatch.setattr(helpers, "_available_memory_gb", lambda: 10.0)
    assert duckdb_memory_limit(0.4) == "4.0GiB"


def test_floor_on_a_starved_machine(monkeypatch):
    monkeypatch.setattr(helpers, "_available_memory_gb", lambda: 0.5)
    assert duckdb_memory_limit(0.4) == f"{config.DUCKDB_MIN_MEMORY_LIMIT_GB:.1f}GiB"


def test_explicit_and_unmeasurable(monkeypatch):
    assert duckdb_memory_limit("6GB") == "6GB"
    monkeypatch.setattr(helpers, "_available_memory_gb", lambda: None)
    assert duckdb_memory_limit(0.4) is None  # DuckDB's own default stands


def test_connection_gets_the_limit(monkeypatch):
    monkeypatch.setattr(helpers, "_available_memory_gb", lambda: 10.0)
    monkeypatch.setattr(config, "DUCKDB_MEMORY_LIMIT", 0.25)
    con = spatial_duckdb_connect()
    limit = con.sql("SELECT current_setting('memory_limit')").fetchone()[0]
    assert limit.startswith("2.4") or limit.startswith("2.5"), limit  # 2.5 GiB, as DuckDB prints it


def test_map_argument_overrides_config(monkeypatch):
    from mapso.map import Map
    monkeypatch.setattr(helpers, "_available_memory_gb", lambda: 10.0)
    limit = Map(memory_limit="3GB").duckdb_con.sql("SELECT current_setting('memory_limit')").fetchone()[0]
    assert limit.startswith("2.7") or limit.startswith("2.8"), limit  # 3GB = 2.79 GiB
    limit = Map(memory_limit=0.8).duckdb_con.sql("SELECT current_setting('memory_limit')").fetchone()[0]
    assert limit.startswith("7.9") or limit.startswith("8.0"), limit
