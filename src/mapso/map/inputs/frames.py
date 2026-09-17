"""
In-memory frames as inputs: polars (eager or lazy), pandas, geopandas and pyarrow.

DuckDB registers any of them as a view directly - no copy, Arrow zero-copy where it can.
The one conversion done here is geometry: geopandas' shapely objects (and a pandas
``object`` column of shapely geometries) become WKB bytes, which the geometry resolver
decodes with ``ST_GeomFromWKB``. WKB rather than WKT because it is several times smaller
and parses faster, and because shapely produces it in C.
"""

from __future__ import annotations

from duckdb import DuckDBPyConnection

from mapso.map.inputs.base import DataInput
from mapso.map.inputs.fingerprint import content_fingerprint


def _is_shapely(value) -> bool:
    try:
        from shapely.geometry.base import BaseGeometry
    except ImportError:
        return False
    return isinstance(value, BaseGeometry)


def _geopandas_to_pandas(gdf):
    """A plain pandas frame with the active geometry as WKB bytes under its own name."""
    geom_name = gdf.geometry.name
    plain = gdf.drop(columns=[geom_name]).copy()
    plain[geom_name] = gdf.geometry.to_wkb()
    return plain


def _shapely_columns_to_wkb(pdf):
    """pandas: any object column whose first non-null value is a shapely geometry -> WKB."""
    import shapely
    for col in pdf.columns:
        if pdf[col].dtype != object:
            continue
        non_null = pdf[col].dropna()
        if len(non_null) and _is_shapely(non_null.iloc[0]):
            pdf = pdf.copy()
            pdf[col] = shapely.to_wkb(pdf[col].to_numpy())
    return pdf


def normalise_frame(obj):
    """Return (frame DuckDB can register, kind label) for a supported frame-like object,
    or (None, None) when `obj` is not one."""
    try:
        import polars as pl
        if isinstance(obj, pl.LazyFrame):
            return obj.collect(), "polars"
        if isinstance(obj, pl.DataFrame):
            return obj, "polars"
    except ImportError:
        pass
    try:
        import geopandas as gpd
        if isinstance(obj, gpd.GeoDataFrame):
            return _geopandas_to_pandas(obj), "geopandas"
    except ImportError:
        pass
    try:
        import pandas as pd
        if isinstance(obj, pd.DataFrame):
            return _shapely_columns_to_wkb(obj), "pandas"
    except ImportError:
        pass
    try:
        import pyarrow as pa
        if isinstance(obj, (pa.Table, pa.RecordBatch)):
            return obj, "arrow"
    except ImportError:
        pass
    return None, None


def frame_size_bytes(frame) -> int:
    """The frame's in-memory footprint in bytes (library-specific estimate)."""
    if hasattr(frame, "estimated_size"):          # polars
        return int(frame.estimated_size(unit="b"))
    if hasattr(frame, "memory_usage"):            # pandas
        return int(frame.memory_usage(deep=True).sum())
    if hasattr(frame, "nbytes"):                  # arrow
        return int(frame.nbytes)
    return 0


class FrameInput(DataInput):
    """A frame already in memory, registered on the connection as a view."""

    kind = "frame"

    def __init__(self, obj, label: str | None = None):
        super().__init__()
        frame, kind = normalise_frame(obj)
        if frame is None:
            raise TypeError(f"not a supported frame: {type(obj).__name__}")
        self._frame = frame
        self._label = label or kind
        self._registered_on: set[int] = set()

    @property
    def frame(self):
        return self._frame

    @property
    def description(self) -> str:
        return f"{self._label} frame ({len(self._frame):,} rows)"

    def from_sql(self, con: DuckDBPyConnection) -> str:
        if id(con) not in self._registered_on:
            con.register(self.view_name, self._frame)
            self._registered_on.add(id(con))
        return self.view_name

    def release(self, con: DuckDBPyConnection) -> None:
        if id(con) in self._registered_on:
            try:
                con.unregister(self.view_name)
            except Exception:  # already gone
                pass
            self._registered_on.discard(id(con))

    def fingerprint(self, con: DuckDBPyConnection) -> str:
        # the frame is in memory already, so hashing its rows is cheap next to the build
        return content_fingerprint(con, self.from_sql(con))

    def size_estimate(self, con: DuckDBPyConnection) -> tuple[int, int]:
        return len(self._frame), frame_size_bytes(self._frame)
