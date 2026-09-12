# Web-Mercator tile calibration: ties the aggregation grid + simplification to tile
# geometry so a given map zoom aggregates to a predictable on-screen density.
# A web map shows the whole world (360deg lon) across TILE_PX * 2**zoom pixels, so one
# degree of longitude spans 2**zoom * TILE_PX / 360 px at that zoom.
TILE_PX = 256
WORLD_LON_DEGREES = 360.0
TARGET_BIN_PX = 1  # features within ~this many screen px merge into one bin
TARGET_SIMPLIFY_PX = 2.5  # line/polygon simplification tolerance, in screen px (only affects
# ST_Simplify on lines/polygons - points aren't simplified - so
# raising it thins line/polygon vertices without touching points)
ZOOM_SIMPLIFICATION_STEP = 2  # pre-simplified tables are generated in steps of this many zooms

DUCKDB_NUMERIC_TYPES = [
    "DOUBLE",
    "FLOAT",
    "INT",
    "INTEGER",
    "DECIMAL",
    "HUGEINT",
    "TINYINT",
    "BIGINT",
    "SMALLINT",
    "UBIGINT",
    "UHUGEINT",
    "UINTEGER",
    "USMALLINT",
    "UTINYINT",
]

DUCKDB_TIMESTAMP_TYPES = ["TIMESTAMP", "TIMESTAMPTZ", "TIME", "DATE", "TIMESTAMP WITH TIME ZONE"]

DUCKDB_GEOM_TYPES_TO_DEFAULT_LAYER = {
    "POINT": "circle",
    "MULTIPOINT": "circle",
    "LINESTRING": "line",
    "MULTILINESTRING": "line",
    "POLYGON": "fill",
    "MULTIPOLYGON": "fill",
}


DUCKDB_GEOM_TYPES_TO_POSSIBLE_LAYER = {
    "POINT": ["circle", "heatmap"],
    "LINESTRING": ["line"],
    "POLYGON": ["fill", "line"],
    "GEOMETRYCOLLECTION": [],
}

DUCKDB_GEOM_TYPES_TO_POSSIBLE_LAYER_VIA_CENTROID = {
    "POINT": ["circle", "heatmap"],
    "LINESTRING": ["line", "circle", "heatmap"],
    "POLYGON": ["fill", "line", "circle", "heatmap"],
    "GEOMETRYCOLLECTION": [],
}

LAYERS_SUPPORTING_COLOR_BY = ["fill", "line", "circle", "marker", "heatmap", "symbol"]
