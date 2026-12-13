# Web-Mercator tile calibration: ties the aggregation grid + simplification to tile
# geometry so a given map zoom aggregates to a predictable on-screen density.
# A web map shows the whole world (360deg lon) across TILE_PX * 2**zoom pixels, so one
# degree of longitude spans 2**zoom * TILE_PX / 360 px at that zoom.
TILE_PX = 256
WORLD_LON_DEGREES = 360.0
TARGET_BIN_PX = 1  # point features within ~this many screen px merge into one bin
# Default bin scale for lines/polygons (DensityPolicy). 1 = same as points (no-op); line/
# polygon-heavy datasets usually want this coarser (e.g. 4-8) - their features are far
# bigger than a px, so a point-calibrated bin merges almost nothing and a dense network
# renders as many small fragments. Per-source override: DensityPolicy(target_bin_px_nonpoint=...)
TARGET_BIN_PX_NONPOINT = 2  # 5
# Optional per-group detail budget for lines/polygons: a (bin x family x dimension) group's
# drawn union keeps only the N largest members (ST_Length for lines, ST_Area for polygons).
# Counts and measures still aggregate over ALL members, so feature conservation, exact
# filtering and density encoding stay exact - only the drawn geometry is budgeted.
# None = keep every member. Per-source override: DensityPolicy(max_features_per_bin=...)
MAX_FEATURES_PER_BIN = 5  # 2
TARGET_SIMPLIFY_PX = 1.0  # line/polygon simplification tolerance, in screen px (only affects
# ST_Simplify on lines/polygons - points aren't simplified - so
# raising it thins line/polygon vertices without touching points)
ZOOM_SIMPLIFICATION_STEP = 1  # pre-simplified tables are generated in steps of this many zooms

# Click selection (get_clicked_data): the default pick radius, in screen px at the click's
# zoom - a feature is "the clicked one" if it lies within this many pixels of the cursor
# (a few km fully zoomed out, a few metres zoomed in). Override per call via
# get_clicked_data(within_meters=...).
CLICK_TOLERANCE_PX = 10

# add_data big-input guard: max estimated line/polygon vertices (WKT coordinate pairs;
# POINT rows excluded) before the build is refused. Vertex count drives the size of the
# GeoJSON pushed to the browser (the whole dataset renders at coarsest zoom on load) -
# ~15 bytes of JSON per vertex on dense line data, so this caps the initial push at a
# browser-safe size.
MAX_INPUT_VERTICES = 5_000_000

# Build-cache fingerprints (mapso.map.inputs.fingerprint): inputs with at most this many
# rows get a CONTENT hash (rows hashed in SQL); larger ones fall back to a METADATA
# fingerprint (query text / file list + row count), since hashing every row just to decide
# whether to read every row defeats the purpose.
FINGERPRINT_CONTENT_MAX_ROWS = 5_000_000

# Columns the pipeline derives from the geometry or uses as tile bookkeeping. Never
# dimensions, measures, partition keys or tooltip columns.
RESERVED_COLUMNS = frozenset({"geom", "centroid", "area", "geom_type", "geom_family",
                              "n_geoms_aggregated", "lon_bin", "lat_bin"})
# Storage-internal columns of the exported parquet (geometry encoding + bbox/centroid
# helpers); never surfaced as filterable/data columns.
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

# DuckDB memory (helpers.spatial_duckdb_connect). DuckDB's own default memory_limit is 80%
# of TOTAL RAM, whatever else is running - so on a busy machine it only starts spilling to
# disk once the machine is already out of memory (on WSL that can take the whole VM down).
# mapso instead caps it at this fraction of the memory AVAILABLE when the map is created
# (Linux: /proc/meminfo MemAvailable), floored at DUCKDB_MIN_MEMORY_LIMIT_GB, so DuckDB
# spills to its temp_directory before the OS has to step in. (0.4, not more: Python, the
# input frame and GEOS allocate outside DuckDB's limit - ~2 GB on the 13M-point example.) A string (e.g. "6GB") sets the
# limit outright; None keeps DuckDB's default.
DUCKDB_MEMORY_LIMIT: str | float | None = 0.4
DUCKDB_MIN_MEMORY_LIMIT_GB = 1.0

# CSV inputs (add_data(path)): DuckDB's read_csv rejects lines over 2 MB by default, and
# geometry written as WKT text easily exceeds that (a pipelines CSV had a 7.8 MB line). mapso raises the limit for CSVs it reads; pass max_line_size= to override. Keep it
# modest: DuckDB sizes each CSV read buffer at 16x this unless buffer_size is given, so
# mapso also sets buffer_size (64 MB lines made 09's three CSV reads each want ~1 GB).
CSV_MAX_LINE_SIZE = 16_000_000
CSV_BUFFER_SIZE = 32_000_000

# Rows per parquet row group in every tile file. Tiles are written in Hilbert order, so a
# row group covers one compact patch of the map and its xmin/xmax/ymin/ymax statistics let
# a viewport skip the rest. Smaller groups mean finer skipping, and over HTTP (a URL tile
# set, read with range requests) fewer bytes: an Amsterdam viewport over Benelux roads z12
# (403 MB) fetched 26 MB in lat/lon order with DuckDB's default 122,880-row groups, 19 MB
# Hilbert-ordered, 7.6 MB Hilbert-ordered with 10k-row groups. The cost: a bigger footer
# (578 KB there, read once per file) and ~1.5% larger files.
PARQUET_ROW_GROUP_SIZE = 10_000

# GeoJSON pushed to the browser: decimals kept per coordinate. DuckDB's ST_AsGeoJSON writes
# full double precision (~17 significant digits, e.g. 103.75156194104312); 6 decimals is
# ~0.1 m on the ground - finer than a pixel at any zoom MapLibre renders - and cuts the
# payload by roughly a third. None = keep full precision.
GEOJSON_DECIMALS: int | None = 6
