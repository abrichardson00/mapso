# Web-Mercator calibration: one degree of longitude spans 2**zoom * TILE_PX / 360 px.
TILE_PX = 256
WORLD_LON_DEGREES = 360.0
TARGET_BIN_PX = 1  # point features within ~this many screen px merge into one bin
TARGET_BIN_PX_NONPOINT = 2  # bin size for lines/polygons, in screen px
MAX_FEATURES_PER_BIN = 5  # members drawn per line/polygon group (counts cover all); None = all
TARGET_SIMPLIFY_PX = 1.0  # line/polygon simplification tolerance, in screen px
ZOOM_SIMPLIFICATION_STEP = 1  # pre-simplified tables are generated in steps of this many zooms

CLICK_TOLERANCE_PX = 10  # click pick radius, in screen px at the click's zoom

MAX_INPUT_VERTICES = 5_000_000  # line/polygon vertices add_data accepts without override

FINGERPRINT_CONTENT_MAX_ROWS = 5_000_000  # above this, fingerprint by metadata, not row hashes

# Columns the pipeline derives or uses for tile bookkeeping: never dimensions or measures.
RESERVED_COLUMNS = frozenset({"geom", "centroid", "area", "geom_type", "geom_family",
                              "n_geoms_aggregated", "lon_bin", "lat_bin"})
# Storage-internal columns of the exported parquet, never shown as data columns.
STORAGE_COLUMNS = frozenset({"geometry", "geom", "xmin", "xmax", "ymin", "ymax",
                             "centroid_lng", "centroid_lat"})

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

# Fraction of AVAILABLE memory (DuckDB's default is 80% of total RAM, which spills too late),
# or a size string like "6GB"; None keeps DuckDB's default.
DUCKDB_MEMORY_LIMIT: str | float | None = 0.4
DUCKDB_MIN_MEMORY_LIMIT_GB = 1.0

# WKT lines exceed DuckDB's 2 MB default; read buffers are 16x this unless buffer_size is set.
CSV_MAX_LINE_SIZE = 16_000_000
CSV_BUFFER_SIZE = 32_000_000

PARQUET_ROW_GROUP_SIZE = 10_000  # small groups let a viewport range-read less of a tile file

GEOJSON_DECIMALS: int | None = 6  # ~0.1 m; None keeps full precision
