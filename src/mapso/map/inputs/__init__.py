"""
Inputs: everything ``add_data`` accepts, reduced to one DuckDB relation.

    resolve(obj) -> DataInput

dispatches on what `obj` is:

- an existing ``DataInput`` - returned as-is
- polars / pandas / geopandas / pyarrow frame - registered as a view (``FrameInput``)
- ``str`` / ``Path`` naming a file, glob, directory or remote URL - read by the matching
  DuckDB reader (``FileInput``); CSV, parquet/GeoParquet, JSON and GDAL vector formats
- ``str`` that is a SQL query, or the name of a table on the map's connection
  (``QueryInput``)
- ``DuckDBPyRelation`` (``RelationInput``), or ``(DuckDBPyConnection, 'table')``
- an ibis ``Table`` on any backend (``IbisInput``)

The geometry resolver (``geometry.py``) then finds or builds the geometry column, and the
guard (``guard.py``) checks the size, both as SQL over the same relation.
"""

from __future__ import annotations

import os
from pathlib import Path

from duckdb import DuckDBPyConnection, DuckDBPyRelation

from mapso.map.inputs.base import DataInput
from mapso.map.inputs.duckdb import (
    QueryInput,
    RelationInput,
    foreign_table_input,
    is_identifier,
    looks_like_query,
    table_exists,
)
from mapso.map.inputs.files import FileInput, looks_like_path
from mapso.map.inputs.frames import FrameInput, normalise_frame
from mapso.map.inputs.geometry import GeometrySpec, detect_geometry, resolve_geometry
from mapso.map.inputs.ibis import IbisInput, is_ibis_table

__all__ = [
    "DataInput", "FrameInput", "FileInput", "QueryInput", "RelationInput", "IbisInput",
    "GeometrySpec", "detect_geometry", "resolve", "resolve_geometry",
]


def resolve(obj, con: DuckDBPyConnection | None = None, **options) -> DataInput:
    """Turn anything add_data accepts into a DataInput (see module docstring).

    :param obj: the input object.
    :param con: the map's connection - needed only to tell a table name from a file name.
    :param options: reader options for file inputs (``hive_partitioning=True``, ...) or
        ``version_column=`` for an ibis input.
    """
    if isinstance(obj, DataInput):
        return obj

    if is_ibis_table(obj):
        return IbisInput(obj, **options)

    frame, _ = normalise_frame(obj)
    if frame is not None:
        return FrameInput(frame)

    if isinstance(obj, DuckDBPyRelation):
        return RelationInput(obj)

    if isinstance(obj, tuple) and len(obj) == 2 and isinstance(obj[0], DuckDBPyConnection):
        return foreign_table_input(obj[0], obj[1])

    if isinstance(obj, Path):
        return FileInput(obj, **options)

    if isinstance(obj, (str, os.PathLike)):
        text = str(obj)
        if looks_like_query(text):
            return QueryInput(text)
        if con is not None and is_identifier(text) and table_exists(con, text):
            return QueryInput(text, is_table=True)
        if looks_like_path(text):
            return FileInput(text, **options)
        raise ValueError(
            f"can't resolve the input {text!r}: it is not an existing file, a supported "
            f"remote URL, a SQL query, or a table on the map's connection"
        )

    raise TypeError(
        f"unsupported input type {type(obj).__name__}: pass a polars/pandas/geopandas/"
        f"pyarrow frame, a file path or URL, a SQL query, a DuckDB relation, "
        f"(connection, 'table') or an ibis table"
    )
