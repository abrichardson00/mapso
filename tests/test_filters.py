from datetime import datetime

import pytest

from map_package.map import Map
from map_package.map.filters import RangeFilter, MultiSelectFilter
from testutil import DATASETS, build_source


@pytest.fixture(scope="module")
def src():
    _, s = build_source("duckdb", DATASETS["grid_points"])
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
    m = Map()
    m.add_data("d", df, storage="duckdb")
    cols = m.sources["d"].columns
    assert cols["s_isodate"]["data_type"] == "TIMESTAMP" and cols["s_isodate"]["default_filter_type"] == "range"
    assert cols["s_isots"]["default_filter_type"] == "range"
    assert cols["s_slash"]["default_filter_type"] == "multiselect"
    assert cols["name"]["default_filter_type"] == "multiselect"


def test_parse_dates_explicit_format():
    import polars as pl
    from datetime import datetime

    df = pl.DataFrame({
        "geom": ["POINT (0 0)", "POINT (1 1)", "POINT (2 2)"],
        "event_date": ["01/02/2020", "06/01/2020", "15/03/2021"],  # dd/mm/yyyy (ambiguous)
    })
    m = Map()
    m.add_data("d", df, storage="duckdb", parse_dates={"event_date": "%d/%m/%Y"})
    col = m.sources["d"].columns["event_date"]
    assert col["data_type"] == "TIMESTAMP"
    assert col["default_filter_type"] == "range"
    assert col["min"] == datetime(2020, 1, 6)  # 06/01/2020 parsed as 6 Jan, not 1 Jun


def test_add_filter_infers_type_from_scan():
    # categorical -> MultiSelectFilter; numeric/timestamp -> RangeFilter
    m = Map()
    m.add_data("d", DATASETS["grid_points"], storage="duckdb")
    m.add_filter("d", "category")
    m.add_filter("d", "value")
    m.add_filter("d", "ts")
    assert {type(f).__name__ for f in m.filters["d"].values()} == {"MultiSelectFilter", "RangeFilter"}
