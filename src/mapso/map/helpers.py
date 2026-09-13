import math

import numpy as np
import polars as pl
import matplotlib.pyplot as plt
import duckdb
from duckdb import DuckDBPyConnection
from io import BytesIO
from pypalettes import load_cmap
from maplibre.basemaps import Basemap, Carto, OpenFreeMap


GLOBAL_MAP_BOUNDS_WKT = "POLYGON((-180 -85.051129, 180 -85.051129, 180 85.051129, -180 85.051129, -180 -85.051129))"

# a WKT coordinate pair ("lon lat"); counting these over a WKT string counts its vertices
_WKT_VERTEX_RE = r"-?\d+(?:\.\d+)?\s+-?\d+(?:\.\d+)?"


def estimate_non_point_vertices(geom: pl.Series, max_sample: int = 200_000) -> int:
    """
    Estimate the total number of vertices (coordinate pairs) in the non-POINT rows of a
    WKT geometry column. Used by the add_data big-input guard: line/polygon vertices are
    what make the GeoJSON pushed to the browser large (the whole dataset is rendered at
    coarsest zoom on load), while POINT rows don't count - point renders are bounded
    regardless of row count (bin-merged at coarse zooms, full-res fallback row-capped).

    Exact for small columns; for larger ones a strided sample is scaled up, so the result
    is an estimate that only errs in the expensive direction by sampling noise.
    """
    n = geom.len()
    if n == 0:
        return 0
    is_point = geom.str.starts_with("POINT")
    n_non_point = int((~is_point).sum())
    if n_non_point == 0:
        return 0
    if n <= max_sample:
        return int(geom.filter(~is_point).str.count_matches(_WKT_VERTEX_RE).sum())
    step = n // max_sample
    sample = geom.gather(pl.arange(0, n, step))
    s_is_point = sample.str.starts_with("POINT")
    s_non_point = int((~s_is_point).sum())
    if s_non_point == 0:
        return 0
    sample_verts = int(sample.filter(~s_is_point).str.count_matches(_WKT_VERTEX_RE).sum())
    return int(sample_verts * n_non_point / s_non_point)


def spatial_duckdb_connect() -> DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; SET arrow_large_buffer_size=true;")
    tables = con.execute("SHOW TABLES").fetchall()
    for (t,) in tables:
        con.execute(f"DROP TABLE {t}")

    con.execute("CREATE SCHEMA IF NOT EXISTS zooms;")
    zoom_tables = con.execute("SHOW TABLES FROM zooms").fetchall()
    for (t,) in zoom_tables:
        con.execute(f"DROP TABLE zooms.{t}")
    return con


def buffer_wkt_polygon(wkt: str, duckdb_con: DuckDBPyConnection, buffer_fraction: float = 0.1) -> str:
    query = f"""
        WITH original AS (
            SELECT ST_GeomFromText('{wkt}') AS geom
        ),
        bounds AS (
            SELECT
                ST_XMin(geom) AS xmin,
                ST_YMin(geom) AS ymin,
                ST_XMax(geom) AS xmax,
                ST_YMax(geom) AS ymax
            FROM original
        ),
        buffered AS (
            SELECT ST_MakeEnvelope(
                MAX(-180.0, xmin - (xmax - xmin) * {buffer_fraction}),
                MAX( -90.0, ymin - (ymax - ymin) * {buffer_fraction}),
                MIN( 180.0, xmax + (xmax - xmin) * {buffer_fraction}),
                MIN(  90.0, ymax + (ymax - ymin) * {buffer_fraction})
            ) AS geom
            FROM bounds
        )
        SELECT ST_AsText(geom) FROM buffered
    """
    return duckdb_con.execute(query).fetchone()[0]


def render_cmap_png(cmap_name, width=300, height=25):
    cmap = load_cmap(cmap_name)

    gradient = np.linspace(0, 1, width)
    gradient = np.vstack([gradient] * height)

    fig, ax = plt.subplots(figsize=(width / 100, height / 100), dpi=100)
    ax.imshow(gradient, aspect="auto", cmap=cmap)
    ax.set_axis_off()

    buf = BytesIO()
    plt.savefig(buf, format="png", bbox_inches="tight", pad_inches=0)
    plt.close(fig)
    buf.seek(0)
    return buf.read()


def bounds_numbers_to_wkt(west, south, east, north) -> str:
    # rectangle polygon, closed ring
    coords = [(west, south), (west, north), (east, north), (east, south), (west, south)]
    coord_str = ", ".join(f"{lon} {lat}" for lon, lat in coords)
    return f"POLYGON(({coord_str}))"


def maplibre_bounds_to_wkt(bounds_dict):
    sw = bounds_dict["_sw"]
    ne = bounds_dict["_ne"]
    return bounds_numbers_to_wkt(sw["lng"], sw["lat"], ne["lng"], ne["lat"])


def maplibre_bounds_to_numbers(bounds_dict):
    """A maplibre view_state bounds dict as (west, south, east, north)."""
    sw = bounds_dict["_sw"]
    ne = bounds_dict["_ne"]
    return (sw["lng"], sw["lat"], ne["lng"], ne["lat"])


def wkt_bounds_to_numbers(wkt: str):
    """Parse a rectangle WKT built by bounds_numbers_to_wkt back to (west, south, east, north)."""
    inner = wkt[wkt.index("(") + 1: wkt.rindex(")")].strip().strip("()")
    parts = inner.split(",")
    west, south = (float(v) for v in parts[0].split())
    east, north = (float(v) for v in parts[2].split())
    return west, south, east, north


def buffer_bounds_numbers(west, south, east, north, buffer_fraction: float = 0.1):
    """
    Expand a (west, south, east, north) viewport outward by a fraction of its own size
    on each side, clamped to the globe. Returns the buffered (west, south, east, north),
    or None for an antimeridian-crossing viewport (west > east), which can't be
    buffered as a single rectangle.
    """
    if east < west:
        return None
    width = east - west
    height = north - south
    return (
        max(-180.0, west - width * buffer_fraction),
        max(-90.0, south - height * buffer_fraction),
        min(180.0, east + width * buffer_fraction),
        min(90.0, north + height * buffer_fraction),
    )


def meters_per_pixel(zoom: float, lat: float) -> float:
    """
    The ground size of one screen pixel (metres) on a web-mercator map at `zoom` and
    `lat` (the standard slippy-map formula; shrinks towards the poles with cos(lat)).
    """
    return 40_075_016.686 * math.cos(math.radians(lat)) / (256 * (2 ** zoom))


def remove_multi_from_geom_type(geom_type: str) -> str:
    return geom_type.removeprefix('MULTI') 


def unwrap_polygon(polygon):
    """ChatGPT's finest"""
    coords = list(polygon.exterior.coords)
    unwrapped = []
    prev_lon = None
    offset = 0
    for lon, lat in coords:
        if prev_lon is not None:
            delta = lon + offset - prev_lon
            if delta > 180:
                offset -= 360
            elif delta < -180:
                offset += 360
        prev_lon = lon + offset
        unwrapped.append((lon + offset, lat))
    return type(polygon)(unwrapped)


def geojson_polygon_to_wkt(geometry: dict) -> str:
    if geometry["type"] != "Polygon":
        raise ValueError("Only Polygon geometries are supported")

    rings = geometry["coordinates"]

    wkt_rings = []
    for ring in rings:
        points = ", ".join(f"{x} {y}" for x, y in ring)
        wkt_rings.append(f"({points})")

    return f"POLYGON ({', '.join(wkt_rings)})"


# --- basemap/theme -----------------------------------------------------------

# Every basemap style maplibre offers, derived straight from its enums so the valid theme
# set is never hand-maintained to match maplibre. Stored as the enums' string values (so
# they can be spelled out in the Map() signature for hover); Carto is listed first, so a
# name shared by both (e.g. "positron") resolves to Carto.
BASEMAP_STYLES: tuple[str, ...] = tuple(dict.fromkeys(s.value for s in [*Carto, *OpenFreeMap]))

# The old "dark"/"light" theme values (and the marimo app themes) resolve to a carto style.
_THEME_ALIASES = {"dark": "dark-matter-nolabels", "light": "voyager-nolabels"}


def normalize_theme(theme: str) -> str:
    """Resolve a theme to a basemap style string (a member of BASEMAP_STYLES). Accepts a
    style name (passed through) or the legacy "dark"/"light" aliases; raises on anything
    else so a bad theme fails fast at Map() construction."""
    theme = _THEME_ALIASES.get(theme, theme)
    if theme not in BASEMAP_STYLES:
        raise ValueError(f"unknown theme {theme!r}; expected one of {list(BASEMAP_STYLES)}")
    return theme


def basemap_style_url(theme: str) -> str:
    """The basemap style URL for a theme string (a member of BASEMAP_STYLES)."""
    try:
        return Basemap.carto_url(theme)
    except ValueError:
        return Basemap.openfreemap_url(theme)
