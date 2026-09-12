
COLORMAPS = ["Apricot", "Amethyst", "Andri", "Anemone", "Antique", "Archambault"]

MIN_ZOOM_SIMPLIFIED = 4

# A zoom high enough that table_to_fetch()/_parquet_for_zoom() always resolve to the
# full-resolution (base) data - used by full_resolution selection queries.
FULL_RES_ZOOM = 10 ** 9
