import geopandas as gpd
import pandas as pd
import polars as pl
import pytest
from shapely.geometry import Point

from map_package.map.preprocess import preprocess_df


def test_latlon_polars_mixed_case():
    out = preprocess_df(pl.DataFrame({"Latitude": [1.0], "Longitude": [3.0], "v": [10]}))
    # POINT is (lon lat) order, original columns preserved
    assert out["geom"].to_list() == ["POINT (3.0 1.0)"]
    assert set(out.columns) == {"Latitude", "Longitude", "v", "geom"}


@pytest.mark.parametrize("lat_name,lon_name", [("lat", "lon"), ("lat", "lng"), ("lat", "long")])
def test_latlon_aliases(lat_name, lon_name):
    out = preprocess_df(pd.DataFrame({lat_name: [5.0], lon_name: [6.0]}))
    assert out["geom"].to_list() == ["POINT (6.0 5.0)"]


def test_existing_geometry_column_is_renamed():
    out = preprocess_df(pl.DataFrame({"geometry": ["POINT (1 2)"], "v": [1]}))
    assert "geom" in out.columns and "geometry" not in out.columns
    assert out["geom"].to_list() == ["POINT (1 2)"]


def test_geopandas_geodataframe():
    gdf = gpd.GeoDataFrame({"v": [1, 2]}, geometry=[Point(1, 2), Point(3, 4)], crs=4326)
    out = preprocess_df(gdf)
    assert out["geom"].to_list() == ["POINT (1 2)", "POINT (3 4)"]
    assert "v" in out.columns


def test_no_geometry_raises():
    with pytest.raises(ValueError, match="Could not detect geometry"):
        preprocess_df(pl.DataFrame({"a": [1]}))
