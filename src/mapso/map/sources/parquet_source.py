"""Back-compatibility shim: import from ``mapso.map.sources.parquet`` instead."""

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
