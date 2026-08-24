
COLORMAPS = ["Apricot", "Amethyst", "Andri", "Anemone", "Antique", "Archambault"]

MAX_ZOOM_SIMPLIFIED = 10  # from this zoom onwards we just show the full resolution data
MIN_ZOOM_SIMPLIFIED = 2
ZOOM_SIMPLIFICATION_STEP = 2  # from zoom MAX_ZOOM_SIMPLIFIED -> generate incremental simplifications in steps

# Zoom calibration: tie the aggregation grid + simplification to Web-Mercator tile
# geometry so a given map zoom aggregates to a predictable on-screen density.
# A web map shows the whole world (360deg lon) across TILE_PX * 2**zoom pixels, so one
# degree of longitude spans 2**zoom * TILE_PX / 360 px at that zoom.
TILE_PX = 256
WORLD_LON_DEGREES = 360.0
# A zoom high enough that table_to_fetch()/_parquet_for_zoom() always resolve to the
# full-resolution (base) data - used by full_resolution selection queries.
FULL_RES_ZOOM = 10 ** 9

TARGET_BIN_PX = 1        # features within ~this many screen px merge into one bin
TARGET_SIMPLIFY_PX = 2.5  # line/polygon simplification tolerance, in screen px (only affects
                          # ST_Simplify on lines/polygons - points aren't simplified - so
                          # raising it thins line/polygon vertices without touching points)
