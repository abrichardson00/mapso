"""
GeoParquetSource: a ParquetSource variant that persists geometry as WKB in a GEOMETRY
column, so the spilled tiles are standard GeoParquet (DuckDB writes the ``geo`` file
metadata automatically). Everything else - the cube aggregation, zoom pyramid, render
budget, filtering - is inherited unchanged; only how geometry is stored and read back
differs (see the encoding hooks on ParquetSource).

Trade-off vs ParquetSource: WKB is far more compact than GeoJSON text for lines/polygons
and the tiles are interoperable (GDAL/QGIS/GeoPandas) and stream well, at the cost of an
``ST_AsGeoJSON`` on the render read (the polygon/line re-aggregation is instead cheaper -
it unions the native geometry with no parse).
"""

from map_package.map.sources.parquet_source import ParquetSource


class GeoParquetSource(ParquetSource):

    def _stored_geom_expr(self) -> str:
        return "geom"

    def _read_projection(self) -> str:
        return "* EXCLUDE (geom, xmin, xmax, ymin, ymax), ST_AsGeoJSON(geom) AS geometry"

    def _geom_read_expr(self) -> str:
        return "geom"

    def _selection_projection(self) -> str:
        return ("* EXCLUDE (xmin, xmax, ymin, ymax, centroid_lng, centroid_lat), "
                "ST_Point(centroid_lng, centroid_lat) AS centroid")
