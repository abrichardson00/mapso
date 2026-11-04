"""Inputs handed to add_data as files/queries, read by DuckDB directly (no dataframe), and
column types staying consistent between full resolution and the zoom tiles."""

import duckdb

from mapso.map import Map
from mapso.map.inputs.files import FileInput
from mapso.map.sources.parquet import cache


def _points_with_dates(con, n=3000, days=400):
    # a DATE column with more distinct days than the dimension budget -> time-bucketed
    con.execute(f"""
        CREATE OR REPLACE TABLE pts AS
        SELECT (i % 60) / 6.0 AS lon, (i // 60) / 6.0 AS lat,
               DATE '2024-01-01' + CAST(i % {days} AS INTEGER) AS day
        FROM range({n}) t(i)
    """)


def test_date_column_keeps_its_type_in_tiles():
    m = Map()
    _points_with_dates(m.duckdb_con)
    m.add_data("d", "pts")
    source = m.sources["d"]
    for key, path in source._parquet_files.items():
        typ = duckdb.sql(f"SELECT typeof(day) FROM read_parquet('{path}') LIMIT 1").fetchone()[0]
        assert typ in ("DATE", "TIMESTAMP"), (key, typ)
        if key != "full":
            full = duckdb.sql(f"SELECT typeof(day) FROM read_parquet('{source._parquet_files['full']}') LIMIT 1").fetchone()[0]
            assert typ == full, f"z{key}: {typ} vs full.parquet {full}"


def test_csv_with_lines_longer_than_duckdbs_default(tmp_path):
    # a WKT linestring of ~3 MB: over DuckDB's 2 MB default max_line_size
    coords = ", ".join(f"{i / 1e5:.5f} {i / 2e5:.5f}" for i in range(150_000))
    path = tmp_path / "long.csv"
    path.write_text(f'name,geom\nlong,"LINESTRING ({coords})"\nshort,"LINESTRING (0 0, 1 1)"\n')
    assert len(path.read_text().splitlines()[1]) > 2_000_000
    m = Map()
    m.add_data("lines", path, override_big_data_warning=True)
    assert m.duckdb_con.sql(f"SELECT count(*) FROM {FileInput(path).from_sql(m.duckdb_con)}").fetchone()[0] == 2


def test_build_format_is_part_of_the_cache_signature():
    m = Map()
    _points_with_dates(m.duckdb_con, n=500, days=5)
    m.add_data("d", "pts")
    assert m.sources["d"]._build_signature()["build_format"] == cache.BUILD_FORMAT_VERSION
