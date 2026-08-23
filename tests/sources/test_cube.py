"""
CubeSource-specific behaviour (its auto-classification and the rationale for its
existence). The cube's cross-source promises - feature conservation and exact filtering
on aggregated views - are exercised generically in test_invariants.py via the capability
lists, not here.
"""
import polars as pl

from map_package.map import Map
from testutil import AGG_POLICY

# a bounds covering all of the (SE-Asian) fields sample
WIDE_WKT = "POLYGON((80 -20, 80 40, 130 40, 130 -20, 80 -20))"
AGG_ZOOM = 3  # zoomed out -> an aggregated cube table is used


def test_auto_classifies_columns(fields_df):
    m = Map()
    m.add_data("fields", fields_df, storage="cube")
    src = m.sources["fields"]
    # low-cardinality categoricals -> dimensions; high-cardinality strings -> passthrough
    assert "Type" in src._dimensions
    assert "Country" in src._dimensions
    assert "Name" in src._passthrough


def test_dimensions_override(fields_df):
    m = Map()
    m.add_data("fields", fields_df, storage="cube", dimensions=["Country"])
    src = m.sources["fields"]
    assert src._dimensions == ["Country"]
    assert "Type" not in src._dimensions  # not chosen -> classified as passthrough/measure


def test_continuous_time_is_bucketed_and_filters_exactly():
    # a high-cardinality (continuous) timestamp becomes a bucketed cube dimension, so a
    # time-range filter on an aggregated view is exact to the bucket granularity.
    from datetime import datetime
    from map_package import synthetic
    from map_package.map.helpers import GLOBAL_MAP_BOUNDS_WKT as GLOBAL
    from map_package.map.filters import RangeFilter

    df = synthetic.timestamped_points(n=3000)
    m = Map()
    m.add_data("d", df, storage="cube", simplification=AGG_POLICY)
    src = m.sources["d"]
    assert "ts" in src._time_bucket
    gran = src._time_bucket["ts"]

    lo, hi = datetime(2020, 1, 1), datetime(2020, 6, 1)
    flt = RangeFilter(src, "ts", "f")
    flt.update_properties({"range_lower": lo, "range_upper": hi})
    got = src.get_data(1, GLOBAL, "AND " + flt.to_sql_condition()).pl()

    truth = m.duckdb_con.sql(
        f"SELECT COUNT(*) FROM d WHERE date_trunc('{gran}', ts) "
        f"BETWEEN TIMESTAMP '{lo}' AND TIMESTAMP '{hi}'"
    ).fetchone()[0]
    assert int(got["n_geoms_aggregated"].sum()) == truth > 0


def test_subbucket_time_selection_is_proportional():
    # a time selection narrower than the bucket contributes PROPORTIONALLY (not the whole
    # bucket, nor nothing): aggregated count ~ true count for uniform data. Full-res is exact.
    from datetime import datetime
    from map_package import synthetic
    from map_package.map.helpers import GLOBAL_MAP_BOUNDS_WKT as GLOBAL
    from map_package.map.filters import RangeFilter

    df = synthetic.timestamped_points(n=20000, span_hours=24 * 120, bbox=(-10, 35, 30, 65))

    def agg_count(src, lo, hi):
        flt = RangeFilter(src, "ts", "f")
        flt.update_properties({"range_lower": lo, "range_upper": hi})
        cond = src.render_filter_condition(flt, 1)     # bucket-overlap WHERE (aggregated zoom)
        weight = src.render_time_weight(flt, 1)        # proportional weight
        out = src.get_data(1, GLOBAL, "AND " + cond, weight).pl()
        return float(out["n_geoms_aggregated"].sum()) if len(out) else 0.0

    for storage in ("cube", "cube_parquet"):
        m = Map()
        m.add_data("e", df, storage=storage, simplification=AGG_POLICY)
        src = m.sources["e"]
        assert src._time_bucket["ts"] == "month"

        # 5 days of a ~31-day bucket -> ~5/31 of the bucket, close to the true full-res count
        truth = df.filter((pl.col("ts") >= datetime(2020, 1, 5)) & (pl.col("ts") <= datetime(2020, 1, 10))).height
        got = agg_count(src, datetime(2020, 1, 5), datetime(2020, 1, 10))
        assert abs(got - truth) < 0.1 * truth, f"{storage}: {got} vs {truth}"

        # a 5-minute window -> essentially nothing (regression: used to show the whole month)
        tiny = agg_count(src, datetime(2020, 1, 5, 12, 0), datetime(2020, 1, 5, 12, 5))
        assert tiny < 5, f"{storage}: tiny window showed {tiny}"

        # full-resolution keeps the exact raw condition and no weighting
        assert "date_trunc" not in src.render_filter_condition(flt := RangeFilter(src, "ts", "f"), 99)
        assert src.render_time_weight(flt, 99) == "1.0"


def test_single_aggregate_filter_is_inexact(fields_df):
    # contrast documenting WHY the cube exists: the plain single-aggregate path can't filter
    # a category correctly at a zoomed-out level - each bin keeps only its MODE category, so
    # a category filter over/under-counts (keeps whole bins whose mode matches, drops bins
    # where it doesn't). The cube gets this exact (see test_exact_categorical_filter...).
    oil_truth = fields_df.filter(pl.col("Type") == "Oil").height

    m = Map()
    m.add_data("fields", fields_df, storage="duckdb", simplification=AGG_POLICY)
    got = m.sources["fields"].get_data(AGG_ZOOM, WIDE_WKT, "AND Type = 'Oil'").pl()
    total = int(got["n_geoms_aggregated"].sum()) if len(got) else 0
    assert total != oil_truth  # inexact (unlike the cube)
