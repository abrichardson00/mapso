"""Map.refresh(): rebuild only when the input changed - for a persisted build (the
manifest's fingerprint) and for the default throwaway one (the fingerprint taken at
build time)."""

import polars as pl
import pytest

from mapso.map import Map


def _write(path, n):
    pl.DataFrame({"lon": [float(i % 50) for i in range(n)],
                  "lat": [float(i % 30) for i in range(n)],
                  "v": list(range(n))}).write_parquet(path)


@pytest.mark.parametrize("persist", [False, True])
def test_refresh_rebuilds_only_on_change(tmp_path, monkeypatch, persist):
    monkeypatch.chdir(tmp_path)  # persist_parquet_files writes temp/{name}/ in the cwd
    path = tmp_path / "pts.parquet"
    _write(path, 100)
    m = Map(render="geojson")
    m.add_data("pts", str(path), persist_parquet_files=persist, selected_by="bounds")
    m.add_circle_layer("pts")
    assert m.refresh("pts") is False

    _write(path, 150)
    assert m.refresh("pts") is True
    full = m.get_data_in_bounds("pts", full_resolution=True).aggregate("count(*)").fetchone()[0]
    assert full == 150
    assert m.refresh("pts") is False


def test_refresh_sql_query_input():
    m = Map(render="geojson")
    m.duckdb_con.execute("CREATE TABLE src AS SELECT range::DOUBLE % 40 AS lon, range::DOUBLE % 20 AS lat FROM range(50)")
    m.add_data("q", "SELECT * FROM src")
    assert m.refresh("q") is False
    m.duckdb_con.execute("INSERT INTO src VALUES (1.5, 2.5)")
    assert m.refresh("q") is True
