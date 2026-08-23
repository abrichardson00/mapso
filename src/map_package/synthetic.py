"""
Deterministic synthetic geo datasets for testing and benchmarking the zoom pipeline -
no large example files to copy between machines.

Every generator returns a polars DataFrame with:
  - ``geom``     : WKT text (point / polygon / linestring)
  - ``category`` : low-cardinality string (a cube dimension), balanced counts
  - ``region``   : low-cardinality string (a cube dimension)
  - ``value``    : numeric (a cube measure)

Coordinates are seeded, so a given call always produces the same data.

    from map_package import synthetic
    df = synthetic.clustered_points(n=5000)
    m.add_data("pts", df, storage="cube")
"""

from datetime import datetime, timedelta

import numpy as np
import polars as pl


def _uniform_geom(n, rng, bbox):
    lon = rng.uniform(bbox[0], bbox[2], n)
    lat = rng.uniform(bbox[1], bbox[3], n)
    return [f"POINT ({lon[i]:.6f} {lat[i]:.6f})" for i in range(n)]

CATEGORIES = ["alpha", "beta", "gamma", "delta"]
REGIONS = ["north", "south", "east", "west"]
_TS_BASE = datetime(2020, 1, 1)
TS_SPAN_DAYS = 10  # ts cycles over this many distinct days (balanced, easy to assert)


def _attrs(n: int, rng: np.random.Generator) -> dict:
    # category/ts are cycled (balanced, easy to assert filter counts); region/value random
    return {
        "category": [CATEGORIES[i % len(CATEGORIES)] for i in range(n)],
        "region": rng.choice(REGIONS, n).tolist(),
        "value": rng.normal(100.0, 20.0, n).round(3).tolist(),
        "ts": [_TS_BASE + timedelta(days=i % TS_SPAN_DAYS) for i in range(n)],
    }


def _point(lon: float, lat: float) -> str:
    return f"POINT ({lon:.6f} {lat:.6f})"


def _square(x0: float, y0: float, x1: float, y1: float) -> str:
    return f"POLYGON (({x0:.6f} {y0:.6f}, {x1:.6f} {y0:.6f}, {x1:.6f} {y1:.6f}, {x0:.6f} {y1:.6f}, {x0:.6f} {y0:.6f}))"


def grid_points(nx: int = 20, ny: int = 20, bbox=(-100, -40, 100, 40)) -> pl.DataFrame:
    """Regular lattice of points - exact, easy-to-reason-about counts (nx*ny)."""
    x0, y0, x1, y1 = bbox
    lon, lat = np.meshgrid(np.linspace(x0, x1, nx), np.linspace(y0, y1, ny))
    lon, lat = lon.ravel(), lat.ravel()
    n = lon.size
    geom = [_point(lon[i], lat[i]) for i in range(n)]
    return pl.DataFrame({"geom": geom, **_attrs(n, np.random.default_rng(0))})


def uniform_points(n: int = 1000, seed: int = 0, bbox=(-180, -85, 180, 85)) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    lon = rng.uniform(bbox[0], bbox[2], n)
    lat = rng.uniform(bbox[1], bbox[3], n)
    geom = [_point(lon[i], lat[i]) for i in range(n)]
    return pl.DataFrame({"geom": geom, **_attrs(n, rng)})


def clustered_points(n: int = 1000, clusters: int = 6, spread: float = 2.0, seed: int = 0,
                     bbox=(-150, -60, 150, 60)) -> pl.DataFrame:
    """Point-heavy hotspots - the case that stresses aggregation the most."""
    rng = np.random.default_rng(seed)
    cx = rng.uniform(bbox[0], bbox[2], clusters)
    cy = rng.uniform(bbox[1], bbox[3], clusters)
    idx = rng.integers(0, clusters, n)
    lon = np.clip(cx[idx] + rng.normal(0, spread, n), -180, 180)
    lat = np.clip(cy[idx] + rng.normal(0, spread, n), -85, 85)
    geom = [_point(lon[i], lat[i]) for i in range(n)]
    return pl.DataFrame({"geom": geom, **_attrs(n, rng)})


def sparse_points(n: int = 40, seed: int = 0) -> pl.DataFrame:
    """A handful of points spread globally (tiny-dataset / no-simplification path)."""
    return uniform_points(n, seed)


def grid_polygons(nx: int = 15, ny: int = 15, bbox=(-100, -40, 100, 40), cell_frac: float = 0.8) -> pl.DataFrame:
    """Grid of small square polygons - dense polygon coverage (nx*ny)."""
    x0, y0, x1, y1 = bbox
    dx, dy = (x1 - x0) / nx, (y1 - y0) / ny
    w, h = dx * cell_frac, dy * cell_frac
    geom = []
    for j in range(ny):
        for i in range(nx):
            ax, ay = x0 + i * dx, y0 + j * dy
            geom.append(_square(ax, ay, ax + w, ay + h))
    n = len(geom)
    return pl.DataFrame({"geom": geom, **_attrs(n, np.random.default_rng(0))})


def big_polygons(n: int = 8, seed: int = 0, bbox=(-150, -60, 150, 60)) -> pl.DataFrame:
    """A few large polygons (country-like)."""
    rng = np.random.default_rng(seed)
    geom = []
    for _ in range(n):
        cx = rng.uniform(bbox[0] + 20, bbox[2] - 20)
        cy = rng.uniform(bbox[1] + 15, bbox[3] - 15)
        w, h = rng.uniform(10, 30), rng.uniform(10, 30)
        geom.append(_square(cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2))
    return pl.DataFrame({"geom": geom, **_attrs(len(geom), rng)})


def lines(n: int = 200, seed: int = 0, bbox=(-120, -50, 120, 50), segments: int = 4) -> pl.DataFrame:
    """Random-walk linestrings."""
    rng = np.random.default_rng(seed)
    geom = []
    for _ in range(n):
        x, y = rng.uniform(bbox[0], bbox[2]), rng.uniform(bbox[1], bbox[3])
        pts = [(x, y)]
        for _s in range(segments):
            x, y = x + rng.normal(0, 3), y + rng.normal(0, 3)
            pts.append((x, y))
        coords = ", ".join(f"{px:.6f} {py:.6f}" for px, py in pts)
        geom.append(f"LINESTRING ({coords})")
    return pl.DataFrame({"geom": geom, **_attrs(n, rng)})


def mixed(seed: int = 0) -> pl.DataFrame:
    """Mixed geometry types in one source."""
    return pl.concat(
        [uniform_points(300, seed), grid_polygons(8, 8), lines(100, seed)],
        how="vertical_relaxed",
    )


def dated_points(n: int = 100_000, seed: int = 0, n_days: int = 1095,
                 bbox=(-180, -85, 180, 85)) -> pl.DataFrame:
    """Large point set with a high-cardinality DATE column spread over n_days.

    For benchmarking date handling / time filtering as a function of row count:
        synthetic.dated_points(n=1_000_000)
    """
    rng = np.random.default_rng(seed)
    base = datetime(2020, 1, 1).date()
    return pl.DataFrame({
        "geom": _uniform_geom(n, rng, bbox),
        "category": [CATEGORIES[i % len(CATEGORIES)] for i in range(n)],
        "date": [base + timedelta(days=int(d)) for d in rng.integers(0, n_days, n)],
        "value": rng.normal(100.0, 20.0, n).round(3).tolist(),
    })


def timestamped_points(n: int = 100_000, seed: int = 0, span_hours: int = 24 * 365,
                       bbox=(-180, -85, 180, 85)) -> pl.DataFrame:
    """Large point set with a high-cardinality TIMESTAMP column spread over span_hours.

    For benchmarking timestamp handling / time filtering as a function of row count:
        synthetic.timestamped_points(n=1_000_000)
    """
    rng = np.random.default_rng(seed)
    base = datetime(2020, 1, 1)
    return pl.DataFrame({
        "geom": _uniform_geom(n, rng, bbox),
        "category": [CATEGORIES[i % len(CATEGORIES)] for i in range(n)],
        "ts": [base + timedelta(seconds=int(s)) for s in rng.integers(0, span_hours * 3600, n)],
        "value": rng.normal(100.0, 20.0, n).round(3).tolist(),
    })


# name -> zero-arg generator (default params), for parametrized tests / benchmarks.
# The large date/timestamp generators above are intentionally excluded (call explicitly).
REGISTRY = {
    "grid_points": grid_points,
    "uniform_points": uniform_points,
    "clustered_points": clustered_points,
    "sparse_points": sparse_points,
    "grid_polygons": grid_polygons,
    "big_polygons": big_polygons,
    "lines": lines,
    "mixed": mixed,
}
