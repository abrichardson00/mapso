from pathlib import Path

import polars as pl
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "test_data"

# a rectangular view over Europe and a polygon inside it (ports data has European ports)
EUROPE_VIEW = {"zoom": 5, "bounds": {"_sw": {"lng": -30, "lat": 30}, "_ne": {"lng": 40, "lat": 70}}}
EUROPE_POLY = {"type": "Polygon", "coordinates": [[[-10, 40], [-10, 60], [20, 60], [20, 40], [-10, 40]]]}
EUROPE_WKT = "POLYGON((-30 30, -30 70, 40 70, 40 30, -30 30))"

# a view/polygon over SE Asia (fields data is Malaysian/SE-Asian oil fields)
SEA_WKT = "POLYGON((100 -5, 100 15, 125 15, 125 -5, 100 -5))"
SEA_POLY = {"type": "Polygon", "coordinates": [[[105, 0], [105, 10], [120, 10], [120, 0], [105, 0]]]}


@pytest.fixture(scope="session")
def ports_df():
    return pl.read_csv(DATA_DIR / "ports.csv")


@pytest.fixture(scope="session")
def countries_df():
    return pl.read_csv(DATA_DIR / "countries.csv")


@pytest.fixture(scope="session")
def fields_df():
    # a small slice keeps the build fast while still exercising polygon geometry
    return pl.read_csv(DATA_DIR / "fields.csv", n_rows=300)
