import math
import re
import sys
import weakref
from io import BytesIO

import duckdb
import numpy as np
from duckdb import DuckDBPyConnection
from maplibre.basemaps import Basemap, Carto, OpenFreeMap
from matplotlib import colors as mcolors
from pypalettes import load_cmap

from mapso import config
from mapso.logs import LOGGER
from mapso.map import config as map_config

GLOBAL_MAP_BOUNDS_WKT = "POLYGON((-180 -85.051129, 180 -85.051129, 180 85.051129, -180 85.051129, -180 -85.051129))"

def _available_memory_gb() -> float | None:
    """Memory available to new allocations right now, or None where it can't be read.
    Linux only: MemAvailable, further capped by this process's cgroup limit (a container,
    a systemd scope) - inside one, /proc/meminfo still reports the whole host."""
    if not sys.platform.startswith("linux"):
        return None
    available = None
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    available = int(line.split()[1]) / 1024**2  # kB -> GiB
                    break
    except OSError:
        return None
    try:  # cgroup v2: headroom = memory.max - memory.current
        with open("/proc/self/cgroup") as f:
            path = f.read().strip().split("::", 1)[-1]
        base = f"/sys/fs/cgroup{path}"
        with open(f"{base}/memory.max") as f:
            limit = f.read().strip()
        if limit != "max":
            with open(f"{base}/memory.current") as f:
                headroom = (int(limit) - int(f.read().strip())) / 1024**3
            available = headroom if available is None else min(available, headroom)
    except (OSError, ValueError):
        pass
    return available


def duckdb_memory_limit(setting: str | float | None = None) -> str | None:
    """The memory_limit mapso gives DuckDB (see config.DUCKDB_MEMORY_LIMIT), or None to keep
    DuckDB's default."""
    setting = config.DUCKDB_MEMORY_LIMIT if setting is None else setting
    if setting is None or isinstance(setting, str):
        return setting
    available = _available_memory_gb()
    if available is None:
        return None  # can't measure: DuckDB's default (80% of total RAM) stands
    return f"{max(config.DUCKDB_MIN_MEMORY_LIMIT_GB, available * float(setting)):.1f}GiB"


# connections spatial has been loaded on (ensure_spatial); weak, so a closed map's
# connection is not kept alive by this
_SPATIAL_LOADED: "weakref.WeakSet[DuckDBPyConnection]" = weakref.WeakSet()


def spatial_available() -> bool:
    """Whether DuckDB's spatial extension can be used here at all. False in Pyodide
    (WASM), where DuckDB publishes no build of it yet - see scripts/check_pyodide.py."""
    return sys.platform != "emscripten"


def ensure_spatial(con: DuckDBPyConnection) -> DuckDBPyConnection:
    """Load DuckDB's spatial extension on `con` (installing it the first time), once.

    Called where mapso actually needs ST_* functions - building a source, a vector tile,
    a polygon/click selection - so a map that only reads a pre-built tile set
    (Map.add_tiles) never loads it, which is what lets that run in Pyodide.
    """
    if con in _SPATIAL_LOADED:
        return con
    try:
        con.execute("LOAD spatial")
    except duckdb.Error:
        try:
            con.execute("INSTALL spatial; LOAD spatial;")
        except duckdb.Error as err:
            if not spatial_available():
                raise RuntimeError(
                    "this needs DuckDB's spatial extension, which is not available in Pyodide "
                    "(WASM) yet: DuckDB publishes no 'wasm_eh_pyodide' build of it "
                    "(scripts/check_wasm_extensions.sh reports when one appears). In WASM, "
                    "show a tile set built elsewhere instead: Map.export_tiles natively, then "
                    "Map.add_tiles in the browser."
                ) from err
            raise
    _SPATIAL_LOADED.add(con)
    return con


def spatial_duckdb_connect(memory_limit: str | float | None = None) -> DuckDBPyConnection:
    """The map's in-memory DuckDB connection. Spatial is NOT loaded here: ensure_spatial
    loads it where it is first needed. `memory_limit` is a fraction of the memory
    available now (0.7) or a size DuckDB understands ("24GB"); None uses
    config.DUCKDB_MEMORY_LIMIT."""
    con = duckdb.connect()
    setting = config.DUCKDB_MEMORY_LIMIT if memory_limit is None else memory_limit
    limit = duckdb_memory_limit(setting)
    if limit is not None:
        # spill to disk (DuckDB's temp_directory) before the machine runs out of memory
        con.execute(f"SET memory_limit = '{limit}'")
        LOGGER.info("duckdb: memory_limit %s (setting: %s)", limit, setting)
    con.execute("SET arrow_large_buffer_size=true;")
    tables = con.execute("SHOW TABLES").fetchall()
    for (t,) in tables:
        con.execute(f"DROP TABLE {t}")

    con.execute("CREATE SCHEMA IF NOT EXISTS zooms;")
    zoom_tables = con.execute("SHOW TABLES FROM zooms").fetchall()
    for (t,) in zoom_tables:
        con.execute(f"DROP TABLE zooms.{t}")
    return con


def buffer_wkt_polygon(wkt: str, duckdb_con: DuckDBPyConnection, buffer_fraction: float = 0.1) -> str:
    ensure_spatial(duckdb_con)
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


def _cielab_lightness(rgb) -> float:
    """CIELAB L* (0 black .. 100 white) of an sRGB triple in 0..1."""
    def linear(c):
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (linear(float(c)) for c in rgb[:3])
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b  # relative luminance (D65 white = 1)
    return 116 * y ** (1 / 3) - 16 if y > 0.008856 else 903.3 * y


def resolve_cmap(colormap) -> mcolors.Colormap | None:
    """A layer's colormap as a matplotlib colormap, or None when it is not one (a solid
    colour). Either a pypalettes NAME ("Sunset2"), or a BLEND: a list of two or more
    colours, interpolated linearly in that order (``["#00796b", "#f5b041"]``)."""
    if isinstance(colormap, (list, tuple)):
        if len(colormap) < 2:
            return None
        try:
            return mcolors.LinearSegmentedColormap.from_list(
                "blend", [mcolors.to_rgb(c) for c in colormap])
        except (ValueError, TypeError):
            return None
    if not isinstance(colormap, str):
        return None
    try:
        return load_cmap(colormap)
    except Exception:
        return None


def colormap_lightness_range(cmap_name) -> tuple[float, float]:
    """(darkest, lightest) CIELAB L* over the colours of a colormap (a name or a blend)."""
    cmap = resolve_cmap(cmap_name)
    n = getattr(cmap, "N", 256)
    colors = cmap.colors if hasattr(cmap, "colors") else [cmap(i / max(n - 1, 1)) for i in range(n)]
    lightness = [_cielab_lightness(mcolors.to_rgb(c)) for c in colors]
    return min(lightness), max(lightness)


def colormap_is_map_safe(cmap_name,
                         lightness_range: tuple[float, float] = map_config.COLORMAP_LIGHTNESS_RANGE) -> bool:
    """Does every colour of the palette sit clear of white and black?

    A class drawn in a near-white or near-black colour disappears into the basemap (black
    on the default dark-matter style, white on positron), so the default palettes
    (`map.config.COLORMAPS`) all have to pass this. Explicit `colormap=` choices are the
    user's; `Layer` only logs when one fails.
    """
    lo, hi = colormap_lightness_range(cmap_name)
    return lightness_range[0] <= lo and hi <= lightness_range[1]


def render_cmap_png(cmap_name, width=300, height=25):
    import matplotlib.pyplot as plt  # heavy; only the colormap preview needs it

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


_WKT_NUMBER = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def wkt_envelope(wkt: str) -> tuple[float, float, float, float]:
    """(west, south, east, north) of any 2D WKT geometry, parsed in Python - so a viewport
    can be turned into numbers without DuckDB's spatial extension."""
    numbers = [float(v) for v in _WKT_NUMBER.findall(wkt[wkt.index("("):])]
    if not numbers or len(numbers) % 2:
        raise ValueError(f"not a 2D WKT geometry: {wkt[:80]!r}")
    xs, ys = numbers[0::2], numbers[1::2]
    return min(xs), min(ys), max(xs), max(ys)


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


# theme="auto": the basemap follows the host page's light/dark scheme, live (the widget
# watches the page - js/src/index.js: pageScheme). (light, dark) - the legacy aliases' styles.
AUTO_THEME = (_THEME_ALIASES["light"], _THEME_ALIASES["dark"])


def resolve_theme(theme) -> tuple[str, tuple[str, str] | None]:
    """(the basemap to open with, the (light, dark) pair to follow the page with or None).

    ``theme`` is a basemap style (fixed), ``"auto"`` (AUTO_THEME, following the page), or
    a ``(light, dark)`` pair of styles (following the page)."""
    if isinstance(theme, str) and theme != "auto":
        return normalize_theme(theme), None
    if theme == "auto":
        pair = AUTO_THEME
    elif isinstance(theme, (tuple, list)) and len(theme) == 2:
        pair = (normalize_theme(theme[0]), normalize_theme(theme[1]))
    else:
        raise ValueError(f"theme must be a basemap style, 'auto' or a (light, dark) pair, not {theme!r}")
    return pair[1], pair


def basemap_style_url(theme: str) -> str:
    """The basemap style URL for a theme string (a member of BASEMAP_STYLES)."""
    try:
        return Basemap.carto_url(theme)
    except ValueError:
        return Basemap.openfreemap_url(theme)
