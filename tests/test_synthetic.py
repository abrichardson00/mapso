import pytest

from map_package import synthetic

_PREFIXES = ("POINT", "MULTIPOINT", "POLYGON", "MULTIPOLYGON", "LINESTRING", "MULTILINESTRING")


@pytest.mark.parametrize("name", list(synthetic.REGISTRY))
def test_generator_shape(name):
    df = synthetic.REGISTRY[name]()
    assert len(df) > 0
    assert {"geom", "category", "region", "value"} <= set(df.columns)
    assert str(df["geom"][0]).upper().startswith(_PREFIXES)
    # category is a low-cardinality dimension
    assert df["category"].n_unique() <= len(synthetic.CATEGORIES)


def test_generators_are_deterministic():
    assert synthetic.uniform_points(n=25)["geom"].to_list() == synthetic.uniform_points(n=25)["geom"].to_list()


def test_grid_counts_are_exact():
    assert len(synthetic.grid_points(nx=10, ny=8)) == 80
    assert len(synthetic.grid_polygons(nx=6, ny=7)) == 42
