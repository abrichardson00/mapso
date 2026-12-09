"""
Per-family binning: points bin on the point scale (centroid placement, unchanged behaviour),
lines/polygons bin on their own (usually coarser) scale by bbox center. Unit tests hit the
DuckDBBackend directly on small hand-built tables; one integration test runs the full
build/render path.
"""
import pytest

from mapso.config import (
    MAX_FEATURES_PER_BIN,
    TARGET_BIN_PX,
    TARGET_BIN_PX_NONPOINT,
    TILE_PX,
    WORLD_LON_DEGREES,
)
from mapso.map.helpers import ensure_spatial, spatial_duckdb_connect
from mapso.simplification import DatasetStats, DensityPolicy, ZoomPlan
from mapso.simplification.backends.duckdb import DuckDBBackend


@pytest.fixture(scope="module")
def con():
    c = ensure_spatial(spatial_duckdb_connect())  # these tests write ST_* SQL themselves
    yield c
    c.close()


def _make_table(con, name, rows):
    """rows: (tag, wkt) pairs -> a base table with the columns build_zoom_tables expects."""
    con.execute(f"DROP TABLE IF EXISTS {name};")
    vals = ", ".join(f"('{tag}', '{wkt}')" for tag, wkt in rows)
    con.execute(f"""
        CREATE TABLE {name} AS
        SELECT tag,
               ST_GeomFromText(wkt) AS geom,
               ST_Centroid(ST_GeomFromText(wkt)) AS centroid,
               ST_Area_Spheroid(ST_GeomFromText(wkt)) AS area,
               1 AS n_geoms_aggregated,
               CAST(ST_GeometryType(ST_GeomFromText(wkt)) AS VARCHAR) AS geom_type
        FROM (VALUES {vals}) AS t(tag, wkt)
    """)


def _build_tile(con, name, rows, point_deg, nonpoint_deg, top_n=None, dims=("tag",)):
    """One zoom level (z2) built straight from the base table; returns its rows.
    `dims` = columns grouped into the (bin x family) groups (the tag, unless testing
    top-N, which needs one group per cell)."""
    _make_table(con, name, rows)
    plan = ZoomPlan(
        2, 2,
        lambda z, family="POINT": point_deg if family == "POINT" else nonpoint_deg,
        lambda z: 1e-6,
        top_n,
    )
    DuckDBBackend(con).build_zoom_tables(name, plan, list(dims), [], [], {})
    return con.sql(f"SELECT * FROM zooms.{name}_2").pl()


def _build_bins(con, name, rows, point_deg, nonpoint_deg):
    """One zoom level (z2) built straight from the base table; returns {tag: (lon_bin, lat_bin)}."""
    tile = _build_tile(con, name, rows, point_deg, nonpoint_deg)
    return {row["tag"]: (row["lon_bin"], row["lat_bin"]) for row in tile.iter_rows(named=True)}


# ---- policy: per-family bin scales ----------------------------------------------

def test_density_policy_family_bin_scales():
    stats = DatasetStats(feature_count=1000, extent_x=10, extent_y=10, is_point_like=False,
                         median_points=10, total_vertices=10000)
    plan = DensityPolicy(target_bin_px=1, target_bin_px_nonpoint=8).plan(stats)
    for z in (0, 5, 10):
        assert plan.bin_length(z) == plan.bin_length(z, "POINT")       # default family
        assert plan.bin_length(z, "LINE") == 8 * plan.bin_length(z, "POINT")
        assert plan.bin_length(z, "POLYGON") == plan.bin_length(z, "LINE")

    # a pinned target_bin_px is a single-scale shorthand (pins every family, previous
    # behaviour); a bare policy takes the global defaults from mapso.config
    flat = DensityPolicy(target_bin_px=24).plan(stats)
    assert flat.bin_length(3, "LINE") == flat.bin_length(3, "POINT")
    bare = DensityPolicy().plan(stats)
    assert bare.bin_length(3, "POINT") == WORLD_LON_DEGREES / 8 * (TARGET_BIN_PX / TILE_PX)
    assert bare.bin_length(3, "LINE") == WORLD_LON_DEGREES / 8 * (TARGET_BIN_PX_NONPOINT / TILE_PX)

    # the non-point scale must not move the pyramid depth (z* is point-calibrated)
    assert plan.max_zoom == DensityPolicy(target_bin_px=1).plan(stats).max_zoom


# ---- backend: placement rule ------------------------------------------------------

def test_nonpoints_placed_by_bbox_center(con):
    # (bin coords avoid .5 ties: DuckDB rounds double->int, half-to-even)
    # line: bbox center (5.5, 1.5) -> (3, 1) on the 2 deg grid; no centroid of this
    # L-shape lands there (arc midpoint (7,0) -> (4, 0), vertex mean -> elsewhere).
    # mp: MULTIPOINT stays on the point rule (mean of points (6.67, 0.33) -> (7, 0), not
    # the bbox center (5, 0.5) -> (5, 0)); a plain point is trivially its own bbox center.
    bins = _build_bins(con, "t_place", [
        ("line_l", "LINESTRING (0 0, 11 0, 11 3)"),
        ("mp", "MULTIPOINT ((0 0), (10 0), (10 1))"),
        ("pt", "POINT (2.3 0.3)"),
    ], point_deg=1.0, nonpoint_deg=2.0)
    assert bins["line_l"] == (3, 1)
    assert bins["mp"] == (7, 0)
    assert bins["pt"] == (2, 0)


def test_per_family_bin_grids(con):
    # 1 deg point grid vs 4 deg non-point grid: the two 1 deg-apart lines share a cell,
    # the two 3 deg-apart points do not.
    bins = _build_bins(con, "t_grid", [
        ("la", "LINESTRING (0 0, 1 0)"),
        ("lb", "LINESTRING (1 0, 2 0)"),
        ("p1", "POINT (0.3 0)"),
        ("p2", "POINT (3.3 0)"),
    ], point_deg=1.0, nonpoint_deg=4.0)
    assert bins["la"] == bins["lb"] == (0, 0)
    assert bins["p1"] == (0, 0)
    assert bins["p2"] == (3, 0)


# ---- backend: family-aware densest-bin probe --------------------------------------

def test_densest_bin_is_family_aware(con):
    # 5 points, one per 1 deg cell, all inside one 4 deg cell; 2 lines sharing one 4 deg cell.
    _make_table(con, "t_probe", [
        ("p1", "POINT (0.2 0.2)"), ("p2", "POINT (1.2 0.2)"), ("p3", "POINT (1.7 0.2)"),
        ("p4", "POINT (0.2 1.2)"), ("p5", "POINT (1.2 1.2)"),
        ("l1", "LINESTRING (0 0, 0.5 0)"), ("l2", "LINESTRING (0.6 0, 1.1 0)"),
    ])
    probe = DuckDBBackend(con).densest_bin
    assert probe("t_probe", {"POINT": 1.0, "LINE": 4.0, "POLYGON": 4.0, "OTHER": 4.0}) == 2
    assert probe("t_probe", {"POINT": 4.0, "LINE": 1.0, "POLYGON": 4.0, "OTHER": 4.0}) == 5
    assert probe("t_probe", {"POINT": 4.0, "LINE": 4.0, "POLYGON": 4.0, "OTHER": 4.0}) == 5


# ---- integration: coarser non-point grid merges line features, loses none ----------

def test_coarser_nonpoint_bin_merges_line_features_not_detail():
    import polars as pl

    from mapso import synthetic
    from testutil import FixedPlanPolicy, build_source, render

    df = pl.concat([synthetic.uniform_points(200, seed=1), synthetic.lines(400, seed=1)],
                   how="vertical_relaxed").select("geom")
    out = {}
    for nonpoint_px in (24, 192):
        policy = FixedPlanPolicy(min_zoom=2, max_zoom=4, target_bin_px=24,
                                 target_bin_px_nonpoint=nonpoint_px)
        _, src = build_source("parquet", df, simplification=policy)
        data = render(src, 4)
        lines = data.filter(pl.col("geom_family") == "LINE")
        pts = data.filter(pl.col("geom_family") == "POINT")
        out[nonpoint_px] = (len(lines), int(lines["n_geoms_aggregated"].sum()), len(pts))

    (fine, cons_fine, pts_fine), (coarse, cons_coarse, pts_coarse) = out[24], out[192]
    assert coarse < fine                    # coarser non-point grid -> fewer merged line features
    assert cons_fine == cons_coarse == 400  # ...and no line is lost either way
    assert pts_fine == pts_coarse           # identical point grid -> identical point result


# ---- backend: per-group top-N detail budget ------------------------------------------

def test_top_n_keeps_largest_lines_but_counts_all(con):
    # three disjoint lines (10 / 5 / 1 deg long) sharing one 100 deg cell.
    rows = [
        ("big", "LINESTRING (0 0, 10 0)"),
        ("mid", "LINESTRING (0 20, 5 20)"),
        ("small", "LINESTRING (0 40, 1 40)"),
    ]
    _build_tile(con, "t_topn_lines", rows, point_deg=1.0, nonpoint_deg=100.0, top_n=2, dims=())
    n, length = con.sql(
        "SELECT n_geoms_aggregated, ST_Length(geom) FROM zooms.t_topn_lines_2").fetchone()
    assert n == 3                        # all members still counted
    assert abs(length - 15.0) < 1e-9     # only the two longest are drawn

    con.execute("DROP TABLE zooms.t_topn_lines_2;")
    _build_tile(con, "t_topn_lines", rows, point_deg=1.0, nonpoint_deg=100.0, dims=())
    length = con.sql("SELECT ST_Length(geom) FROM zooms.t_topn_lines_2").fetchone()[0]
    assert abs(length - 16.0) < 1e-9     # no budget -> every member drawn


def test_top_n_polygons_ranked_by_area(con):
    # three squares (100 / 1 / 0.25 deg^2) sharing one 100 deg cell.
    rows = [
        ("big", "POLYGON ((0 0, 10 0, 10 10, 0 10, 0 0))"),
        ("mid", "POLYGON ((0 20, 1 20, 1 21, 0 21, 0 20))"),
        ("small", "POLYGON ((0 40, 0.5 40, 0.5 40.5, 0 40.5, 0 40))"),
    ]
    _build_tile(con, "t_topn_poly", rows, point_deg=1.0, nonpoint_deg=100.0, top_n=2, dims=())
    n, area = con.sql(
        "SELECT n_geoms_aggregated, ST_Area(geom) FROM zooms.t_topn_poly_2").fetchone()
    assert n == 3                        # all members still counted
    assert abs(area - 101.0) < 1e-9      # only the two largest are drawn


def test_top_n_never_drops_points(con):
    # points merge to one weighted point regardless; the budget must not touch them.
    rows = [("p1", "POINT (0.1 0)"), ("p2", "POINT (0.2 0)"), ("p3", "POINT (0.4 0)")]
    _build_tile(con, "t_topn_pts", rows, point_deg=1.0, nonpoint_deg=100.0, top_n=1, dims=())
    n, x = con.sql(
        "SELECT n_geoms_aggregated, ST_X(ST_Centroid(geom)) FROM zooms.t_topn_pts_2").fetchone()
    assert n == 3
    assert abs(x - 7 / 30) < 1e-9        # weighted mean of ALL three points


def test_policy_max_features_per_bin_default_and_override():
    assert DensityPolicy().max_features_per_bin == MAX_FEATURES_PER_BIN
    assert DensityPolicy(max_features_per_bin=5).max_features_per_bin == 5
    stats = DatasetStats(feature_count=10, extent_x=1, extent_y=1, is_point_like=True,
                         median_points=1, total_vertices=10)
    assert DensityPolicy(max_features_per_bin=5).plan(stats).max_features_per_bin == 5
    assert DensityPolicy().plan(stats).max_features_per_bin == MAX_FEATURES_PER_BIN


# ---- integration: top-N budgets drawn detail, conserves counts -----------------------

def test_top_n_budgets_line_detail_without_losing_features():
    import json

    import polars as pl

    from mapso import synthetic
    from testutil import FixedPlanPolicy, build_source, render

    df = synthetic.lines(400, seed=1).select("geom")

    def line_stats(top_n):
        policy = FixedPlanPolicy(min_zoom=2, max_zoom=4, target_bin_px=24,
                                 target_bin_px_nonpoint=768, max_features_per_bin=top_n)
        _, src = build_source("parquet", df, simplification=policy)
        lines = render(src, 4).filter(pl.col("geom_family") == "LINE")
        vertices = 0
        for g in lines["geometry"].to_list():
            gj = json.loads(g)
            if gj["type"] == "LineString":
                vertices += len(gj["coordinates"])
            elif gj["type"] == "MultiLineString":
                vertices += sum(len(c) for c in gj["coordinates"])
        return int(lines["n_geoms_aggregated"].sum()), vertices

    cons_none, verts_none = line_stats(None)
    cons_n, verts_n = line_stats(3)
    assert cons_none == cons_n == 400   # counts conserved either way
    assert verts_n < verts_none         # drawn detail is budgeted


def test_detail_budget_bounds_the_parts_of_every_level():
    # above the base level a member is a whole multi-part union of the level below, so
    # ranking members alone kept every part all the way up; each member is now also
    # trimmed to its N largest parts, so the coarse levels stop carrying the fine ones
    from mapso import synthetic
    from mapso.map import Map
    from testutil import FixedPlanPolicy

    n = 2
    m = Map()
    # dense (many lines per bin), so the coarse groups have many members to budget
    m.add_data("l", synthetic.lines(n=20_000, segments=2, bbox=(0, 0, 10, 10)),
               simplification=FixedPlanPolicy(0, 8, target_bin_px_nonpoint=24, max_features_per_bin=n))
    src = m.sources["l"]
    coarsest = src.layout.parquet_files[min(src.layout.zoom_levels)]
    parts, rows = m.duckdb_con.sql(
        f"SELECT sum(ST_NumGeometries(geom)), count(*) FROM read_parquet('{coarsest}')"
    ).fetchone()
    # a group draws at most n members of at most n parts each - though a union still
    # nodes crossing parts into a few more (before the trim: ~14 parts per row here)
    assert parts <= rows * n * n * 2
    total = m.duckdb_con.sql(
        f"SELECT sum(n_geoms_aggregated) FROM read_parquet('{coarsest}')").fetchone()[0]
    assert total == 20_000  # the counts still cover every feature
