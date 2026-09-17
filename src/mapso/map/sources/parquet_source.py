"""Back-compatibility shim: the source now lives in the ``mapso.map.sources.parquet``
package (one module per responsibility). Import from there."""

from mapso.map.sources.parquet import (  # noqa: F401
    MANIFEST_VERSION,
    Bbox,
    GeometryEncoding,
    GeoParquetSource,
    ParquetSource,
    SourceLayout,
)

__all__ = ["ParquetSource", "GeoParquetSource", "Bbox", "MANIFEST_VERSION", "SourceLayout",
           "GeometryEncoding"]
