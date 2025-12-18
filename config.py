from maplibre import LayerType

COLORMAPS = ["Amethyst", "Andri", "Anemone", "Antique", "Apricot", "Archambault"]

LAYER_TYPES_DICT = {'fill' : LayerType.FILL, 'line' : LayerType.LINE, 'circle' : LayerType.CIRCLE, 'heatmap' : LayerType.HEATMAP}
LAYER_TYPES = sorted(list(LAYER_TYPES_DICT.keys()))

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
    'POINT' : 'circle', 
    'MULTIPOINT' : 'circle', 
    'LINESTRING' : 'line', 
    'MULTILINESTRING' : 'line', 
    'POLYGON' : 'fill',
    'MULTIPOLYGON' : 'fill'
}


DUCKDB_GEOM_TYPES_TO_POSSIBLE_LAYER = {
    'POINT' : ['circle', 'heatmap'], 
    'LINESTRING' : ['line'], 
    'POLYGON' : ['fill', 'line'],
    'GEOMETRYCOLLECTION' : []
}

DUCKDB_GEOM_TYPES_TO_POSSIBLE_LAYER_VIA_CENTROID = {
    'POINT' : ['circle', 'heatmap'], 
    'LINESTRING' : ['line', 'circle', 'heatmap'], 
    'POLYGON' : ['fill', 'line', 'circle', 'heatmap'],
    'GEOMETRYCOLLECTION' : []
}

LAYERS_SUPPORTING_COLOR_BY = [
    'fill', 
    'line',
    'circle',
    'marker',
    'heatmap',
    'symbol'
]
