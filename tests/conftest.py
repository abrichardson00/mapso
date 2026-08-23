from pathlib import Path

import polars as pl
import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = REPO_ROOT / "test_data"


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
