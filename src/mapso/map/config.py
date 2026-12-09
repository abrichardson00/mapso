
# The default palettes offered for layers (the first is the default colormap). Every
# entry must pass helpers.colormap_is_map_safe: no colour lighter or darker than
# COLORMAP_LIGHTNESS_RANGE (CIELAB L*), because a near-white or near-black class vanishes
# into the basemap - black on the default dark-matter, white on positron (the old
# "Amethyst" ended in #000000, "Anemone" in #F1F4EE). tests/test_colormaps.py enforces it.
# The first six are qualitative (categories), then two sequential (numeric columns) and
# one diverging.
COLORMAPS = [
    "Hokusai1", "Tiepolo", "Nizami", "Derain", "Antique", "Bold",
    "Starfish", "Sunset2",
    "OskarSchlemmer",
]
COLORMAP_LIGHTNESS_RANGE = (25.0, 85.0)  # CIELAB L* bounds every default palette colour must respect

# colour for a feature the colour-by column says nothing about: a NULL (Overture buildings
# mostly have no height; a tile bin whose members all lack one is NULL too) or a category
# value the column scan never saw. Without it MapLibre falls back to ITS default, which
# is black - invisible on the default dark basemap. A mid grey reads as "no data" on both
# light and dark basemaps.
MISSING_VALUE_COLOR = "#888888"

MIN_ZOOM_SIMPLIFIED = 4

# A zoom high enough that table_to_fetch()/_parquet_for_zoom() always resolve to the
# full-resolution (base) data - used by full_resolution selection queries.
FULL_RES_ZOOM = 10 ** 9


# ---- vector tiles (add_data(render="mvt"), see sources/parquet/tiles.py) ----------------
# The MVT grid: coordinates are quantised to MVT_EXTENT units per tile side, and features
# are kept MVT_BUFFER units past each edge so lines/polygons join up across tiles.
MVT_EXTENT = 4096
MVT_BUFFER = 64
# The vector-tile counterpart of RENDER_FEATURE_BUDGET, per TILE: a denser tile steps to a
# coarser pyramid level. A viewport shows ~4-20 tiles, and MapLibre decodes each one on a
# worker, so this is well under the viewport budget.
TILE_FEATURE_BUDGET = 20_000
# The deepest tile zoom requested. Past it MapLibre over-zooms the z16 tile (4096 units
# over a z16 tile is ~15 cm at the equator - finer than any zoom shows).
TILE_MAX_ZOOM = 16
