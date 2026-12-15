
# Layer palettes, the first the default. Each must pass helpers.colormap_is_map_safe (no
# colour near white or black, which vanish into a basemap); tests/test_colormaps.py checks.
COLORMAPS = [
    "Hokusai1", "Tiepolo", "Nizami", "Derain", "Antique", "Bold",
    "Starfish", "Sunset2",
    "OskarSchlemmer",
]
COLORMAP_LIGHTNESS_RANGE = (25.0, 85.0)  # CIELAB L* bounds for every default palette colour

# for a NULL or unseen value in the colour-by column; MapLibre's own fallback is black
MISSING_VALUE_COLOR = "#888888"

MIN_ZOOM_SIMPLIFIED = 4

FULL_RES_ZOOM = 10 ** 9  # a zoom that always resolves to the full-resolution data

# crossfilter counts raw features up to this many in view (tile counts are wrong per bin)
CROSSFILTER_FULL_RES_MAX_ROWS = 250_000


# ---- vector tiles (render="mvt") ----
MVT_EXTENT = 4096  # tile grid units per side
MVT_BUFFER = 64  # units kept past each edge so lines/polygons join across tiles
TILE_FEATURE_BUDGET = 20_000  # per tile; a denser tile steps to a coarser level
TILE_MAX_ZOOM = 16  # MapLibre over-zooms past this
