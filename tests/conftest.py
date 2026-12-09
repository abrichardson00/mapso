from pathlib import Path

import polars as pl
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
# the small example datasets committed with the repo (see examples/example_data.py)
DATA_DIR = REPO_ROOT / "data"


@pytest.fixture(scope="session")
def ports_df():
    # ~12k UN/LOCODE ports as latitude/longitude points
    return pl.read_parquet(DATA_DIR / "ports.parquet")


@pytest.fixture(scope="session")
def countries_df():
    # one point per country (Natural Earth's label point), no polygon
    return pl.read_parquet(DATA_DIR / "countries.parquet").select(
        pl.col("country").alias("Country"),
        "continent",
        "subregion",
        "population",
        pl.col("label_lat").alias("latitude"),
        pl.col("label_lon").alias("longitude"),
    )


@pytest.fixture(scope="session")
def country_polygons_df():
    # 177 country polygons (WKB in `geometry`): low-cardinality continent/subregion,
    # high-cardinality country names
    return pl.read_parquet(DATA_DIR / "countries.parquet")
