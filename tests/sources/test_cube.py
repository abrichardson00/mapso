"""
Cube-aggregation behaviour of the unified ParquetSource: its column auto-classification
(dimensions / measures / passthrough) and timestamp bucketing. The cross-source promises -
feature conservation and exact filtering on aggregated views - are exercised generically in
test_invariants.py via the capability lists, not here.
"""
import polars as pl

from mapso.map import Map
from testutil import AGG_POLICY, VARIATIONS


def test_auto_classifies_columns(country_polygons_df):
    m = Map()
    m.add_data("fields", country_polygons_df, storage="geoparquet")
    src = m.sources["fields"]
    # low-cardinality categoricals -> dimensions; high-cardinality strings -> passthrough
    assert "continent" in src._dimensions
    assert "subregion" in src._dimensions
    assert "country" in src._passthrough


def test_dimensions_override(country_polygons_df):
    m = Map()
    m.add_data("fields", country_polygons_df, storage="geoparquet", dimensions=["continent"])
    src = m.sources["fields"]
    assert src._dimensions == ["continent"]
    assert "subregion" not in src._dimensions  # not chosen -> classified as passthrough/measure


def test_continuous_time_is_bucketed_and_filters_exactly():
    # a high-cardinality (continuous) timestamp becomes a bucketed cube dimension, so a
    # time-range filter on an aggregated view is exact to the bucket granularity.
    from datetime import datetime

    from mapso import synthetic
    from mapso.map.filters import RangeFilter
    from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT as GLOBAL

    df = synthetic.timestamped_points(n=3000)
    m = Map()
    m.add_data("d", df, storage="geoparquet", simplification=AGG_POLICY)
    src = m.sources["d"]
    src.FULL_RES_FALLBACK_MAX_ROWS = 0  # force the aggregated tile path (not the full-res fallback)
    assert "ts" in src._time_bucket
    gran = src._time_bucket["ts"]

    lo, hi = datetime(2020, 1, 1), datetime(2020, 6, 1)
    flt = RangeFilter(src, "ts", "f")
    flt.update_properties({"range_lower": lo, "range_upper": hi})
    got = src.get_data(1, GLOBAL, "AND " + flt.to_sql_condition()).pl()

    # the base table is dropped after the parquet spill, so compute truth from df directly
    # (DuckDB queries the local polars frame via replacement scan)
    truth = m.duckdb_con.sql(
        f"SELECT COUNT(*) FROM df WHERE date_trunc('{gran}', ts) "
        f"BETWEEN TIMESTAMP '{lo}' AND TIMESTAMP '{hi}'"
    ).fetchone()[0]
    assert int(got["n_geoms_aggregated"].sum()) == truth > 0


def test_subbucket_time_selection_is_proportional():
    # a time selection narrower than the bucket contributes PROPORTIONALLY (not the whole
    # bucket, nor nothing): aggregated count ~ true count for uniform data. Full-res is exact.
    from datetime import datetime

    from mapso import synthetic
    from mapso.map.filters import RangeFilter
    from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT as GLOBAL

    df = synthetic.timestamped_points(n=20000, span_hours=24 * 120, bbox=(-10, 35, 30, 65))

    def agg_count(src, lo, hi):
        flt = RangeFilter(src, "ts", "f")
        flt.update_properties({"range_lower": lo, "range_upper": hi})
        cond = src.render_filter_condition(flt, 1)     # bucket-overlap WHERE (aggregated zoom)
        weight = src.render_time_weight(flt, 1)        # proportional weight
        out = src.get_data(1, GLOBAL, "AND " + cond, weight).pl()
        return float(out["n_geoms_aggregated"].sum()) if len(out) else 0.0

    for storage in VARIATIONS:
        m = Map()
        m.add_data("e", df, storage=storage, simplification=AGG_POLICY)
        src = m.sources["e"]
        src.FULL_RES_FALLBACK_MAX_ROWS = 0  # force the aggregated tile path (not the full-res fallback)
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
