from datetime import datetime

import polars as pl
import pytest

from mapso import synthetic
from mapso.map import Map
from mapso.map.filters import MultiSelectFilter, RangeFilter
from testutil import AGG_POLICY, DATASETS, build_source

WORLD = {"_sw": {"lng": -180, "lat": -85}, "_ne": {"lng": 180, "lat": 85}}


def _rendered_count(m, name="d"):
    """Sum of n_geoms_aggregated over the layer's current features (drives radius/size)."""
    return sum(f["properties"]["n_geoms_aggregated"] for f in m.sources[name].data_geojson["features"])


@pytest.fixture(scope="module")
def src():
    _, s = build_source("geoparquet", DATASETS["grid_points"])
    return s


def test_multiselect_sql_and_maplibre(src):
    f = MultiSelectFilter(src, "category", "f")
    f.selected = ["alpha", "gamma"]
    assert f.to_sql_condition() == "(category IN ('alpha', 'gamma'))"
    expr = f.to_maplibre_property()
    assert expr[0] == "match" and ["alpha", "gamma"] in expr


def test_multiselect_empty_matches_nothing(src):
    f = MultiSelectFilter(src, "category", "f")
    f.selected = []
    assert f.to_sql_condition() == "FALSE"


def test_range_numeric_sql(src):
    f = RangeFilter(src, "value", "f")
    f.update_properties({"range_lower": 10, "range_upper": 20})
    assert f.to_sql_condition() == "(value BETWEEN 10 AND 20)"
    assert not f.is_timestamp


def test_range_timestamp_sql(src):
    f = RangeFilter(src, "ts", "f")
    assert f.is_timestamp
    f.update_properties({"range_lower": datetime(2020, 1, 2), "range_upper": datetime(2020, 1, 4)})
    cond = f.to_sql_condition()
    assert "TIMESTAMP '2020-01-02" in cond and "TIMESTAMP '2020-01-04" in cond


def test_iso_date_strings_detected_as_timestamps():
    import polars as pl

    df = pl.DataFrame({
        "geom": ["POINT (0 0)", "POINT (1 1)", "POINT (2 2)"],
        "s_isodate": ["2020-01-01", "2020-06-01", "2021-01-01"],
        "s_isots": ["2020-01-01 12:30:00", "2020-06-01 00:00:00", "2021-01-01 23:59:59"],
        "s_slash": ["01/02/2020", "06/01/2020", "01/01/2021"],  # ambiguous -> left categorical
        "name": ["alpha-one", "beta-two", "gamma-three"],       # has '-' but not a date
    })
    m = Map(render="geojson")
    m.add_data("d", df, storage="geoparquet")
    cols = m.sources["d"].columns
    assert cols["s_isodate"]["data_type"] == "TIMESTAMP" and cols["s_isodate"]["default_filter_type"] == "range"
    assert cols["s_isots"]["default_filter_type"] == "range"
    assert cols["s_slash"]["default_filter_type"] == "multiselect"
    assert cols["name"]["default_filter_type"] == "multiselect"


def test_parse_dates_explicit_format():
    from datetime import datetime

    import polars as pl

    df = pl.DataFrame({
        "geom": ["POINT (0 0)", "POINT (1 1)", "POINT (2 2)"],
        "event_date": ["01/02/2020", "06/01/2020", "15/03/2021"],  # dd/mm/yyyy (ambiguous)
    })
    m = Map(render="geojson")
    m.add_data("d", df, storage="geoparquet", parse_dates={"event_date": "%d/%m/%Y"})
    col = m.sources["d"].columns["event_date"]
    assert col["data_type"] == "TIMESTAMP"
    assert col["default_filter_type"] == "range"
    assert col["min"] == datetime(2020, 1, 6)  # 06/01/2020 parsed as 6 Jan, not 1 Jun


def test_filter_change_restyles_aggregated_view():
    # a filter change must update the AGGREGATED values that drive styling (radius/colour by
    # n_geoms_aggregated etc.) via the server-side refetch - not merely hide features. On the
    # cube this is exact.
    df = synthetic.clustered_points(n=2000, clusters=6)
    m = Map(render="geojson")
    m.add_data("d", df, selected_by=["bounds"], storage="geoparquet", simplification=AGG_POLICY)
    m.add_layer("d", "circle")
    m.show()
    z = m.sources["d"].min_zoom_simplified
    m._handle_update({"type": "change", "name": "view_state", "new": {"zoom": z, "bounds": WORLD}})
    assert _rendered_count(m) == 2000  # all features accounted for before filtering

    flt = MultiSelectFilter(m.sources["d"], "category", "cat")
    m.filters["d"]["cat"] = flt
    flt.selected = ["alpha"]
    m._update_filter_property("d", "cat", {})

    truth = df.filter(pl.col("category") == "alpha").height
    assert _rendered_count(m) == truth  # styling value re-aggregated to the filtered subset


def test_client_side_filter_is_view_only():
    # a client_side=True filter hides features in the map (maplibre set_filter) WITHOUT
    # re-fetching, so the underlying render data is NOT re-aggregated. It is excluded from
    # the render SQL but still honoured by selection queries.
    df = synthetic.clustered_points(n=2000, clusters=6)
    m = Map(render="geojson")
    m.add_data("d", df, selected_by=["bounds"], storage="geoparquet", simplification=AGG_POLICY)
    m.add_layer("d", "circle")
    m.add_filter("d", "category", filter_name="cat", client_side=True)
    m.show()
    z = m.sources["d"].min_zoom_simplified
    m._handle_update({"type": "change", "name": "view_state", "new": {"zoom": z, "bounds": WORLD}})

    m.filters["d"]["cat"].selected = ["alpha"]
    m._update_filter_property("d", "cat", {})

    # data is untouched (browser hides via set_filter); render SQL omits it; selection keeps it
    assert _rendered_count(m) == 2000
    assert m._build_source_filter_sql("d", z) == ""
    assert "category" in m._build_source_filter_sql("d", z, include_client_side=True)


def test_client_side_defaults_to_false_server_side():
    m = Map(render="geojson")
    m.add_data("d", DATASETS["grid_points"], storage="geoparquet")
    m.add_filter("d", "category")                       # default
    m.add_filter("d", "value", client_side=True)        # explicit opt-in
    filters = m.filters["d"]
    assert filters["d_category_multiselect"].client_side is False
    assert filters["d_value_range"].client_side is True


def test_add_filter_is_idempotent():
    # re-adding the same (source, column, filter type) is a no-op - a re-run notebook
    # cell must not pile up _2/_3 duplicates; the original filter object is kept.
    m = Map(render="geojson")
    m.add_data("d", DATASETS["grid_points"], storage="geoparquet")
    f1 = m.add_filter("d", "category")
    f2 = m.add_filter("d", "category")
    assert f1 is f2
    assert list(m.filters["d"]) == ["d_category_multiselect"]
    # an explicit name is a different slot
    f3 = m.add_filter("d", "category", filter_name="my_cat")
    assert f3 is not f1 and "my_cat" in m.filters["d"]


def test_add_filter_infers_type_from_scan():
    # categorical -> MultiSelectFilter; numeric/timestamp -> RangeFilter
    m = Map(render="geojson")
    m.add_data("d", DATASETS["grid_points"], storage="geoparquet")
    m.add_filter("d", "category")
    m.add_filter("d", "value")
    m.add_filter("d", "ts")
    assert {type(f).__name__ for f in m.filters["d"].values()} == {"MultiSelectFilter", "RangeFilter"}
