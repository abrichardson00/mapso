import numpy as np
import matplotlib.pyplot as plt
import duckdb
from duckdb import DuckDBPyConnection
from io import BytesIO
from pypalettes import load_cmap


GLOBAL_MAP_BOUNDS_WKT = "POLYGON((-180 -85.051129, 180 -85.051129, 180 85.051129, -180 85.051129, -180 -85.051129))"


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


def maplibre_bounds_to_wkt(bounds_dict):

    sw = bounds_dict["_sw"]
    ne = bounds_dict["_ne"]

    west = sw["lng"]
    south = sw["lat"]
    east = ne["lng"]
    north = ne["lat"]

    # rectangle polygon, closed ring
    coords = [(west, south), (west, north), (east, north), (east, south), (west, south)]

    coord_str = ", ".join(f"{lon} {lat}" for lon, lat in coords)
    return f"POLYGON(({coord_str}))"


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
