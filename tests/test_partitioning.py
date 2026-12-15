"""
The big-input guard (add_data(max_input_gb=..., override_big_data_warning=...)) and the
partitioned build (add_data(partitions=[...])):

- the guard refuses to build an oversized input unless overridden, and its error message
  suggests partition columns found by a light scan of the data; a vertex-count limit
  (max_input_vertices) additionally guards against small-but-vertex-dense line/polygon
  inputs that would push a browser-OOM-sized GeoJSON (POINT rows don't count, and the
  whole input is measured even when partitioned)
- the partitioned build writes hive-style {col}={value} directories, drops its in-memory
  tables, and renders BIT-FOR-BIT like the unpartitioned build of the same data (tile
  groups include the partition value, so nothing collides across partitions)
- filters on a partition column stay exact and prune to that partition's files
- validation: nulls, high cardinality, unsafe values, missing/reserved columns, the
  partition-count cap; a re-add with different partition columns wipes stale directories
"""
import os
import shutil

import polars as pl
import pytest

from mapso import synthetic
from mapso.config import MAX_INPUT_VERTICES
from mapso.map import Map
from mapso.map.partitions import suggest_partition_columns, validate_partitions
from testutil import AGG_POLICY, GLOBAL_WKT, render

_RESERVED = {"geom", "centroid", "area", "geom_type", "geom_family", "n_geoms_aggregated",
             "lon_bin", "lat_bin"}
GRID_POLY = {"type": "Polygon",
             "coordinates": [[[-50, -30], [-50, 30], [50, 30], [50, -30], [-50, -30]]]}


def _tiny_limit(df, fraction=0.5):
    """A max_input_gb below the (fraction-scaled) estimated input size, so the guard trips."""
    return df.estimated_size(unit="b") * fraction / 1e9


# ---- the big-input guard -------------------------------------------------------------

def test_guard_blocks_oversized_input():
    m = Map()
    df = synthetic.uniform_points(500)
    with pytest.raises(ValueError, match="too large to build/render safely"):
        m.add_data("d", df, max_input_gb=_tiny_limit(df))
    assert "d" not in m.sources


def test_guard_message_suggests_partitions_and_override():
    m = Map()
    df = synthetic.uniform_points(2000)
    df = df.with_columns(pl.Series("uid", [f"u{i}" for i in range(df.height)]))
    with pytest.raises(ValueError) as ei:
        m.add_data("d", df, max_input_gb=_tiny_limit(df))
    msg = str(ei.value)
    assert "partitions=[" in msg
    assert ("category" in msg) or ("region" in msg) or ("ts" in msg)  # a real suggestion
    assert "uid" not in msg.split("partitions=")[1].split(")")[0]    # high-cardinality not suggested
    assert "override_big_data_warning=True" in msg


def test_guard_override_proceeds():
    m = Map()
    df = synthetic.uniform_points(500)
    m.add_data("d", df, max_input_gb=_tiny_limit(df), override_big_data_warning=True)
    assert "d" in m.sources


def test_guard_disabled_with_none():
    m = Map()
    m.add_data("d", synthetic.uniform_points(500), max_input_gb=None)
    assert "d" in m.sources


def test_guard_measures_largest_partition_when_partitioning():
    # the total trips the limit, but the largest partition (~1/4 of the data) is under it
    m = Map()
    df = synthetic.uniform_points(1000)  # category cycles over 4 balanced values
    total = df.estimated_size(unit="b")
    m.add_data("d", df, partitions=["category"], max_input_gb=total * 0.6 / 1e9)
    assert "d" in m.sources
    # ...and the same input WITHOUT partitioning trips the same limit
    m2 = Map()
    with pytest.raises(ValueError, match="too large"):
        m2.add_data("d", df, max_input_gb=total * 0.6 / 1e9)


def _dense_lines(n_lines=30_000, n_verts=40, seed=7):
    """A small-bytes, vertex-dense line dataset: 30k lines x 40 vertices = 1.2M vertices."""
    import numpy as np
    rng = np.random.default_rng(seed)
    geoms = []
    for _ in range(n_lines):
        x, y = rng.uniform(-180, 180), rng.uniform(-85, 85)
        coords = []
        for _ in range(n_verts):
            x += rng.normal(0, 0.1)
            y += rng.normal(0, 0.1)
            coords.append(f"{x:.4f} {y:.4f}")
        geoms.append("LINESTRING (" + ", ".join(coords) + ")")
    return pl.DataFrame({"geom": geoms, "category": ["a", "b"] * (n_lines // 2)})


def _dense_lines_sql(n_lines, n_verts=40):
    """The same shape as _dense_lines, as a SQL query rather than a frame: the vertex
    guard runs over the input relation, so it never has to exist in Python. That keeps
    this cheap even at the (large) default vertex limit."""
    coords = ", ".join(f"{i * 0.001} {i * 0.001}" for i in range(n_verts))
    return (f"SELECT 'LINESTRING ({coords})' AS geom, "
            f"CASE WHEN r % 2 = 0 THEN 'a' ELSE 'b' END AS category "
            f"FROM range({n_lines}) t(r)")


def test_vertex_guard_blocks_dense_lines():
    # bytes-small (the byte guard is far from tripping) but just over the DEFAULT vertex
    # limit - which is a tuning knob, so the input is sized from it rather than pinned
    m = Map()
    n_lines = MAX_INPUT_VERTICES // 40 + 1_000
    with pytest.raises(ValueError, match="too large to build/render safely") as ei:
        m.add_data("d", _dense_lines_sql(n_lines))
    assert "max_input_vertices" in str(ei.value)
    assert "max_input_gb" not in str(ei.value)  # really is the vertex limit that tripped
    assert "d" not in m.sources


def test_vertex_guard_message_names_limit_and_options():
    m = Map()
    with pytest.raises(ValueError) as ei:
        m.add_data("d", _dense_lines(2_000, 40), max_input_vertices=50_000)
    msg = str(ei.value)
    assert "max_input_vertices" in msg
    assert "override_big_data_warning=True" in msg
    assert "partitioning does NOT shrink the rendered payload" in msg


def test_vertex_guard_override_proceeds():
    m = Map()
    df = _dense_lines(2_000, 40)  # 80k vertices
    m.add_data("d", df, max_input_vertices=50_000, override_big_data_warning=True)
    assert "d" in m.sources


def test_vertex_guard_disabled_with_none():
    m = Map()
    df = _dense_lines(2_000, 40)
    m.add_data("d", df, max_input_vertices=None)
    assert "d" in m.sources


def test_vertex_guard_points_excluded():
    # 500 points = 500 vertices, which would trip a 100-vertex limit if POINT rows
    # counted - they don't (point renders are bounded by binning + the full-res cap)
    m = Map()
    m.add_data("d", synthetic.uniform_points(500), max_input_vertices=100)
    assert "d" in m.sources


def test_estimate_non_point_vertices():
    """The guard counts vertices in SQL over the input relation (it used to walk a polars
    Series of WKT with a regex), so the unit under test is an expression + a FROM."""
    from mapso.map.helpers import spatial_duckdb_connect
    from mapso.map.inputs.guard import estimate_non_point_vertices

    con = spatial_duckdb_connect()

    def count(wkts, sample_rows=200_000):
        rel = ("(SELECT * FROM (VALUES " + ", ".join(f"('{w}')" for w in wkts) + ") t(g))"
               if wkts else "(SELECT NULL::VARCHAR AS g WHERE false)")
        return estimate_non_point_vertices(con, rel, "ST_GeomFromText(g)", len(wkts),
                                           sample_rows=sample_rows)

    # 5 lines x 3 vertices; the 5 POINT rows are excluded
    assert count(["POINT (0 0)"] * 5 + ["LINESTRING (0 0, 1 1, 2 2)"] * 5) == 15
    assert count([]) == 0
    assert count(["POINT (0 0)"] * 10) == 0
    # MULTIPOINT is excluded too - it renders as points, not as an outline
    assert count(["MULTIPOINT (0 0, 1 1)"] * 10) == 0
    assert count(["POLYGON ((0 0, 1 0, 1 1, 0 0))"] * 4) == 16  # 4 rings x 4 vertices

    # the sampling path (rows > sample_rows): uniform data, so the scaled estimate is exact
    big = "(SELECT 'LINESTRING (0 0, 1 1)' AS g FROM range(500000))"
    assert estimate_non_point_vertices(con, big, "ST_GeomFromText(g)", 500_000,
                                       sample_rows=1_000) == 1_000_000


def test_vertex_guard_measures_whole_input_when_partitioning():
    # partitioning bounds build memory, not the rendered payload - the vertex guard
    # still measures the whole input
    m = Map()
    df = _dense_lines(4_000, 40)  # 160k vertices
    with pytest.raises(ValueError, match="max_input_vertices"):
        m.add_data("d", df, partitions=["category"], max_input_vertices=50_000)
    # ...and partitioning on the same data under the limit builds fine
    m2 = Map()
    m2.add_data("d", df, partitions=["category"], max_input_vertices=50_000 * 4)
    assert "d" in m2.sources


# ---- the partition-column suggestion scan ---------------------------------------------

def test_suggest_partition_columns():
    df = synthetic.uniform_points(2000)
    df = df.with_columns(pl.Series("uid", [f"u{i}" for i in range(df.height)]))
    df = df.with_columns(pl.lit(1.0).alias("const"))
    vals = df["category"].to_list()
    vals[0] = None  # a null-bearing column must not be suggested
    df = df.with_columns(pl.Series("cat_null", vals))

    sug = suggest_partition_columns(df)
    assert sug
    assert all(c in ("category", "region", "ts") for c in sug)
    assert "uid" not in sug and "const" not in sug and "cat_null" not in sug and "geom" not in sug


def test_suggest_empty_frame():
    assert suggest_partition_columns(pl.DataFrame({"a": pl.Series([], dtype=pl.Utf8)})) == []


# ---- validation ------------------------------------------------------------------------

def test_validate_rejects_nulls():
    df = pl.DataFrame({"a": [1, 2, None]})
    with pytest.raises(ValueError, match="null"):
        validate_partitions(df, ["a"], 50, _RESERVED)


def test_validate_rejects_missing_column():
    with pytest.raises(ValueError, match="not a column"):
        validate_partitions(pl.DataFrame({"a": [1, 2]}), ["nope"], 50, _RESERVED)


def test_validate_rejects_high_cardinality():
    df = pl.DataFrame({"a": list(range(60))})
    with pytest.raises(ValueError, match="distinct values"):
        validate_partitions(df, ["a"], 50, _RESERVED)


def test_validate_rejects_unsafe_values():
    df = pl.DataFrame({"a": ["ok", "bad/bad"]})
    with pytest.raises(ValueError, match="not safe"):
        validate_partitions(df, ["a"], 50, _RESERVED)


def test_validate_rejects_reserved_columns():
    df = pl.DataFrame({"geom": ["x", "y"]})
    with pytest.raises(ValueError, match="reserved"):
        validate_partitions(df, ["geom"], 50, _RESERVED)


def test_validate_rejects_too_many_partitions():
    # coprime moduli -> every row is a distinct (c1, c2) combination
    n = 5000
    df = pl.DataFrame({"c1": [i % 97 for i in range(n)], "c2": [i % 89 for i in range(n)]})
    with pytest.raises(ValueError, match="at most"):
        validate_partitions(df, ["c1", "c2"], 100, _RESERVED)


def test_validate_returns_existing_combos_sorted():
    df = pl.DataFrame({"a": ["b", "a", "b"], "n": [2, 1, 1]})
    assert validate_partitions(df, ["a", "n"], 50, _RESERVED) == [
        {"a": "a", "n": 1}, {"a": "b", "n": 1}, {"a": "b", "n": 2}
    ]


# ---- the partitioned build --------------------------------------------------------------

# deterministic, so tests can rebuild the same frame to check against
PART_DF = synthetic.grid_points(20, 20)


@pytest.fixture
def part_map():
    # one partition per category value; persist so the layout can be inspected
    m = Map(render="geojson")  # the test inspects the pushed world GeoJSON
    m.add_data("grid_part", PART_DF, partitions=["category"], persist_parquet_files=True,
               simplification=AGG_POLICY)
    m.add_layer("grid_part", "circle")
    m.show()
    yield m
    shutil.rmtree(os.path.join("temp", "grid_part"), ignore_errors=True)


def test_partitioned_layout(part_map):
    m, src, df = part_map, part_map.sources["grid_part"], PART_DF
    base = os.path.join("temp", "grid_part")
    cats = sorted(df["category"].unique().to_list())
    assert 1 < len(cats) <= 50
    for c in cats:
        d = os.path.join(base, f"category={c}")
        assert os.path.isfile(os.path.join(d, "full.parquet"))
        for z in src._zoom_levels:
            assert os.path.isfile(os.path.join(d, f"z{z}.parquet"))

    # the partition column is restored by the read, but not stored in the files
    # (hive_partitioning=0: read the bare file, without the path-derived column)
    file_cols = m.duckdb_con.sql(
        f"SELECT * FROM read_parquet('{os.path.join(base, f'category={cats[0]}', 'full.parquet')}', hive_partitioning=0) LIMIT 1"
    ).pl().columns
    assert "category" not in file_cols
    read_cols = m.duckdb_con.sql(
        f"SELECT * FROM {src._read_sql(src._parquet_files['full'])} LIMIT 1"
    ).pl().columns
    assert "category" in read_cols


def test_partitioned_build_drops_in_memory_tables(part_map):
    rows = part_map.duckdb_con.sql("SELECT table_name FROM information_schema.tables").fetchall()
    assert not [t for (t,) in rows if t == "grid_part" or t.startswith("grid_part_")]


def test_partitioned_render_equals_unpartitioned(part_map):
    m = Map(render="geojson")
    m.add_data("plain", PART_DF, simplification=AGG_POLICY)
    a, b = m.sources["plain"], part_map.sources["grid_part"]
    assert a._zoom_levels == b._zoom_levels
    assert len(a.data_geojson["features"]) == len(b.data_geojson["features"])
    for z in [0, 2, 6, 10 ** 9]:
        x, y = a.get_data(z, GLOBAL_WKT).pl(), b.get_data(z, GLOBAL_WKT).pl()
        assert len(x) == len(y)
        assert int(x["n_geoms_aggregated"].sum()) == int(y["n_geoms_aggregated"].sum())


def test_partition_column_filter_exact_on_aggregated_view(part_map):
    src, df = part_map.sources["grid_part"], PART_DF
    src.FULL_RES_FALLBACK_MAX_ROWS = 0  # force the aggregated-tile path
    truth = df.filter(pl.col("category").is_in(["alpha", "beta"])).height
    got = render(src, 1, filter_sql="AND category IN ('alpha', 'beta')")
    assert int(got["n_geoms_aggregated"].sum()) == truth


def test_partition_column_filter_via_map_filters(part_map):
    # the full filter plumbing: a multiselect filter on the partition column re-fetches
    # and the world cache ends up holding exactly that partition's features
    m, src = part_map, part_map.sources["grid_part"]
    m.add_filter("grid_part", "category")
    m._handle_update({"type": "change", "name": "view_state", "new": {
        "zoom": 0.5, "bounds": {"_sw": {"lng": -180, "lat": -85},
                                "_ne": {"lng": 180, "lat": 85}}}})
    flt = next(iter(m.filters["grid_part"].values()))
    m._update_filter_property("grid_part", flt.name, {"selected": ["alpha"]})
    nsum = sum(f["properties"].get("n_geoms_aggregated", 0) for f in src.world_geojson["features"])
    assert nsum == PART_DF.filter(pl.col("category") == "alpha").height


def test_partitioned_read_prunes_files(part_map):
    # a filter matching a proper subset of the partitions prunes to those files
    # (a filter matching exactly ONE file gets constant-folded from metadata, so no
    # scan node appears in the plan at all)
    m, src = part_map, part_map.sources["grid_part"]
    plan = m.duckdb_con.sql(
        f"EXPLAIN SELECT COUNT(*) FROM {src._read_sql(src._parquet_files['full'])} "
        f"WHERE category IN ('alpha', 'beta')"
    ).fetchone()[1]
    assert "File Filters" in plan
    scanning, total = plan.split("Scanning Files:")[1].split()[0].split("/")
    assert 0 < int(scanning) < int(total)


def test_int_and_multi_column_partition():
    df = synthetic.grid_points(12, 12)
    df = df.with_columns(pl.Series("year", [2020 + (i % 3) for i in range(df.height)]).cast(pl.Int32))
    m = Map()
    m.add_data("p", df, partitions=["year", "region"], simplification=AGG_POLICY)
    src = m.sources["p"]
    assert src._parquet_files["full"].count(os.sep + "*") == 2  # nested hive dirs

    data = src.get_data(10 ** 9, GLOBAL_WKT).pl()
    assert len(data) == df.height
    assert data["year"].dtype == pl.Int32  # hive value restored with its original type

    got = src.get_data(10 ** 9, GLOBAL_WKT, "AND year = 2021 AND region = 'north'").pl()
    truth = df.filter((pl.col("year") == 2021) & (pl.col("region") == "north")).height
    assert len(got) == truth


def test_partition_column_forced_into_dimensions_despite_override():
    df = synthetic.grid_points(10, 10)
    m = Map()
    m.add_data("d", df, partitions=["region"], dimensions=["category"], simplification=AGG_POLICY)
    src = m.sources["d"]
    assert "region" in src._dimensions
    assert "category" in src._dimensions


def test_partitioned_selection_matches_unpartitioned():
    df = synthetic.grid_points(12, 12)
    m1 = Map()
    m1.add_data("a", df, selected_by=["polygon"], simplification=AGG_POLICY)
    m2 = Map()
    m2.add_data("b", df, partitions=["category"], selected_by=["polygon"], simplification=AGG_POLICY)
    for m in (m1, m2):
        m.current_zoom = 5
        m.bounds_wkt = GLOBAL_WKT
        m._handle_update({"type": "change", "name": "draw_features_created",
                         "new": [{"id": "p1", "geometry": GRID_POLY}]})
    n1 = len(m1._get_data_in_polygon("a", "p1").pl())
    n2 = len(m2._get_data_in_polygon("b", "p1").pl())
    assert n1 == n2 > 0


def test_partitioned_bounds_selection_full_res():
    df = synthetic.grid_points(12, 12)
    m = Map()
    m.add_data("d", df, partitions=["region"], selected_by=["bounds"], simplification=AGG_POLICY)
    data = m.get_data_in_bounds("d", full_resolution=True).pl()
    assert len(data) == df.height
    assert "region" in data.columns


def test_readd_with_different_partitions_wipes_stale_dirs():
    df = synthetic.grid_points(10, 10)
    try:
        m = Map()
        m.add_data("d", df, partitions=["category"], persist_parquet_files=True,
                   simplification=AGG_POLICY)
        m.add_data("d", df, partitions=["region"], persist_parquet_files=True,
                   simplification=AGG_POLICY)
        src = m.sources["d"]
        # manifest.json is the build cache's bookkeeping, not a partition dir
        entries = [e for e in os.listdir(os.path.join("temp", "d")) if e != "manifest.json"]
        assert not [e for e in entries if e.startswith("category=")], "stale partition dirs"
        assert all(e.startswith("region=") for e in entries)
        assert len(src.get_data(10 ** 9, GLOBAL_WKT).pl()) == df.height
    finally:
        shutil.rmtree(os.path.join("temp", "d"), ignore_errors=True)
