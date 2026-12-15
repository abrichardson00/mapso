"""The build cache: mostly what must fail to match (changed data, policy or options)."""
import json
import subprocess
import sys
import textwrap

import polars as pl
import pytest

from mapso.map import Map
from mapso.map.sources.parquet_source import MANIFEST_VERSION
from mapso.simplification.policies import DensityPolicy


def frame(seed=0, n=4000):
    return pl.DataFrame({
        "geom": [f"POINT({(i * 7 + seed) % 90} {(i * 13 + seed) % 45})" for i in range(n)],
        "cat": ["a", "b", "c", "d"] * (n // 4),
        "v": list(range(n)),
    })


@pytest.fixture()
def build(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def _build(df=None, **kwargs):
        m = Map()
        m.add_data("cached", frame() if df is None else df,
                   persist_parquet_files=True, **kwargs)
        return m.sources["cached"]

    return _build


def test_identical_rerun_reuses_the_build(build):
    assert build()._from_cache is False
    assert build()._from_cache is True


def test_changed_data_rebuilds(build):
    build()
    assert build(frame(seed=1))._from_cache is False


def test_a_single_changed_cell_rebuilds(build):
    """Same schema and row count but different values must not match."""
    df = frame()
    build(df)
    edited = df.with_columns(
        pl.when(pl.col("v") == 0).then(pl.lit("POINT(1 1)")).otherwise(pl.col("geom")).alias("geom")
    )
    assert build(edited)._from_cache is False


def test_reordered_rows_reuse_the_build(build):
    """Reordered input rows still hit the cache."""
    df = frame()
    build(df)
    assert build(df.reverse())._from_cache is True


def test_renamed_column_rebuilds(build):
    df = frame()
    build(df)
    assert build(df.rename({"v": "value"}))._from_cache is False


def test_changed_policy_rebuilds(build):
    build()
    assert build(simplification=DensityPolicy(target_per_bin=32.0))._from_cache is False


def test_changed_column_options_rebuild(build):
    build()
    assert build(dimensions=["cat"])._from_cache is False
    assert build(dimensions=["cat"])._from_cache is True
    assert build(dimension_max_cardinality=3)._from_cache is False


def test_rebuild_flag_forces_a_rebuild(build):
    build()
    assert build(rebuild=True)._from_cache is False


def test_stale_manifest_version_rebuilds(build, tmp_path):
    build()
    manifest_path = tmp_path / "temp" / "cached" / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    assert manifest["manifest_version"] == MANIFEST_VERSION
    manifest["manifest_version"] = MANIFEST_VERSION - 1
    manifest_path.write_text(json.dumps(manifest))
    assert build()._from_cache is False


def test_missing_tile_rebuilds(build, tmp_path):
    source = build()
    (tmp_path / "temp" / "cached" / f"z{max(source._zoom_levels)}.parquet").unlink()
    assert build()._from_cache is False


def test_no_cache_without_a_stable_directory(tmp_path, monkeypatch):
    """No cache with the default throwaway temp dir."""
    monkeypatch.chdir(tmp_path)
    m = Map()
    m.add_data("throwaway", frame())
    assert m.sources["throwaway"]._cache_is_usable() is False


def test_cached_source_renders_the_same_as_a_fresh_build(build):
    """A source restored from cache renders and classifies like the built one."""
    fresh = build()
    cached = build()
    assert cached._from_cache is True

    assert cached._zoom_levels == fresh._zoom_levels
    assert cached._dimensions == fresh._dimensions
    assert cached._measures == fresh._measures
    assert cached._passthrough == fresh._passthrough
    assert cached.geometry_types == fresh.geometry_types
    assert set(cached.columns) == set(fresh.columns)

    world = "POLYGON((-180 -85, 180 -85, 180 85, -180 85, -180 -85))"
    for zoom in (0, 5, 14):
        assert len(cached.get_data(zoom, world).pl()) == len(fresh.get_data(zoom, world).pl())


def test_fingerprint_is_stable_across_processes(tmp_path):
    """The fingerprint is the same in a new process (a notebook restart)."""
    script = textwrap.dedent("""
        import polars as pl
        from mapso.map.helpers import spatial_duckdb_connect
        from mapso.map.inputs import resolve
        df = pl.DataFrame({"geom": [f"POINT({i} {i})" for i in range(500)],
                           "c": ["a", "b"] * 250})
        con = spatial_duckdb_connect()
        print(resolve(df, con).fingerprint(con))
    """)
    path = tmp_path / "fp.py"
    path.write_text(script)
    runs = {subprocess.run([sys.executable, str(path)], capture_output=True, text=True,
                           check=True).stdout.strip() for _ in range(3)}
    assert len(runs) == 1, f"fingerprint differed between processes: {runs}"
    assert runs.pop().startswith("content:")


def test_content_fingerprint_ignores_row_order():
    """The content fingerprint ignores row order."""
    from mapso.map.helpers import spatial_duckdb_connect
    from mapso.map.inputs import resolve

    con = spatial_duckdb_connect()
    df = frame(n=400)
    shuffled = df.sample(fraction=1.0, shuffle=True, seed=3)
    assert shuffled.to_dicts() != df.to_dicts()  # really is a different order
    assert resolve(df, con).fingerprint(con) == resolve(shuffled, con).fingerprint(con)


def test_content_fingerprint_notices_a_renamed_column():
    """A renamed column changes the fingerprint."""
    from mapso.map.helpers import spatial_duckdb_connect
    from mapso.map.inputs import resolve

    con = spatial_duckdb_connect()
    df = frame(n=400)
    assert resolve(df, con).fingerprint(con) != resolve(df.rename({"v": "value"}), con).fingerprint(con)
