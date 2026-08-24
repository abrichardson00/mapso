"""
Source-variation invariants. Universal invariants run against every source in
`VARIATIONS`; capability invariants run only against the sources that promise them
(`CONSERVES_FEATURES`, `EXACT_AGGREGATED_FILTER`). Add a source to the relevant list in
testutil and it's covered - nothing here is specific to a particular implementation.
"""
import polars as pl
import pytest

from testutil import (
    DATASETS,
    GLOBAL_WKT,
    VARIATIONS,
    CONSERVES_FEATURES,
    EXACT_AGGREGATED_FILTER,
    AGG_POLICY,
    build_source,
    render,
)

ZOOMS = [1, 6, 14]  # aggregated ... full resolution


# ---- universal: every source variation --------------------------------------------

@pytest.mark.parametrize("storage", VARIATIONS)
@pytest.mark.parametrize("dataset", list(DATASETS))
def test_builds_renders_and_aggregates(dataset, storage):
    _, src = build_source(storage, DATASETS[dataset])
    counts = {z: len(render(src, z)) for z in ZOOMS}
    assert all(c > 0 for c in counts.values())                 # renders at every zoom
    assert counts[ZOOMS[0]] <= counts[ZOOMS[-1]]               # coarse never > full-res


@pytest.mark.parametrize("storage", VARIATIONS)
@pytest.mark.parametrize("dataset", ["grid_points", "clustered_points"])
def test_coarse_zoom_meaningfully_aggregates(dataset, storage):
    # pin the bin size so this tests aggregation itself, not the global TARGET_BIN_PX default
    _, src = build_source(storage, DATASETS[dataset], simplification=AGG_POLICY)
    assert len(render(src, 1)) < len(render(src, 14)) * 0.5


# ---- capability: sources that promise feature conservation -------------------------

@pytest.mark.parametrize("storage", CONSERVES_FEATURES)
@pytest.mark.parametrize("dataset", ["grid_points", "clustered_points", "grid_polygons", "lines"])
def test_feature_conservation(dataset, storage):
    df = DATASETS[dataset]
    _, src = build_source(storage, df, simplification=AGG_POLICY)
    # summing the per-bin counts of an aggregated view must equal the input feature count
    data = render(src, 3)
    assert int(data["n_geoms_aggregated"].sum()) == len(df)


@pytest.mark.parametrize("storage", VARIATIONS)
def test_mixed_geometry_aggregates_every_type(storage):
    # a mixed points+lines+polygons source keeps each geometry family at aggregated zoom
    # (grouped by family) instead of collapsing everything to points - so a fill / line /
    # circle layer each still has something to draw zoomed out.
    from map_package import synthetic

    _, src = build_source(storage, synthetic.mixed(), simplification=AGG_POLICY)
    families = set(render(src, 1)["geom_family"].to_list())
    assert {"POINT", "LINE", "POLYGON"} <= families


# ---- capability: sources that promise exact filtering on aggregated views ----------

@pytest.mark.parametrize("storage", EXACT_AGGREGATED_FILTER)
@pytest.mark.parametrize("dataset", ["grid_points", "clustered_points", "grid_polygons"])
def test_exact_categorical_filter_on_aggregated_view(dataset, storage):
    from map_package.map.filters import MultiSelectFilter

    df = DATASETS[dataset]
    _, src = build_source(storage, df, simplification=AGG_POLICY)
    src.FULL_RES_FALLBACK_MAX_ROWS = 0  # test the aggregated tile path, not the full-res fallback
    flt = MultiSelectFilter(src, "category", "f")
    flt.selected = ["alpha", "beta"]
    truth = df.filter(pl.col("category").is_in(["alpha", "beta"])).height
    got = render(src, 1, filter_sql="AND " + flt.to_sql_condition())
    assert int(got["n_geoms_aggregated"].sum()) == truth


@pytest.mark.parametrize("storage", VARIATIONS)
def test_selective_filter_on_nondimension_shows_at_aggregated_zoom(storage):
    # the filter-ANY-column guarantee: a filter on a high-cardinality, non-dimension column
    # (here a unique id) still shows the matching feature at a zoomed-out aggregated zoom,
    # via the full-resolution fallback - the information is not lost to aggregation.
    df = DATASETS["grid_points"]
    df = df.with_columns(pl.Series("uid", [f"id_{i}" for i in range(len(df))]))
    _, src = build_source(storage, df, simplification=AGG_POLICY)
    assert "uid" not in src._dimensions  # high-cardinality -> not a group key

    got = src.get_data(1, GLOBAL_WKT, "AND uid = 'id_0'").pl()
    assert len(got) == 1
    assert got["uid"][0] == "id_0"


@pytest.mark.parametrize("storage", EXACT_AGGREGATED_FILTER)
@pytest.mark.parametrize("dataset", ["grid_points", "clustered_points"])
def test_exact_time_range_filter_on_aggregated_view(dataset, storage):
    # low-cardinality time is auto-detected as a cube dimension, so time filtering an
    # aggregated view is exact (high-cardinality/continuous time would need bucketing).
    from datetime import datetime
    from map_package.map.filters import RangeFilter

    df = DATASETS[dataset]
    _, src = build_source(storage, df, simplification=AGG_POLICY)
    src.FULL_RES_FALLBACK_MAX_ROWS = 0  # test the aggregated tile path, not the full-res fallback
    flt = RangeFilter(src, "ts", "f")
    lo, hi = datetime(2020, 1, 1), datetime(2020, 1, 5)
    flt.update_properties({"range_lower": lo, "range_upper": hi})
    truth = df.filter((pl.col("ts") >= lo) & (pl.col("ts") <= hi)).height
    got = render(src, 1, filter_sql="AND " + flt.to_sql_condition())
    assert int(got["n_geoms_aggregated"].sum()) == truth
