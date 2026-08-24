"""
LEGACY / UNMAINTAINED - kept for reference, not part of the supported API.

This is the Track-2 (JS / duckdb-wasm) serialization artifact. The project is currently
Python-first, so this module is frozen: it has no test coverage, does not handle
ParquetSource (whose in-memory tables are dropped after export), and will be rewritten
or removed when the WASM path is picked up again. Don't build on it.

IR (intermediate representation) bundle: serialize a Map's processed data + configured
sources/layers/filters to a self-contained directory that BOTH runtimes can consume:

  - the native Python widget (Track 1), and
  - a future lightweight JS/duckdb-wasm widget (Track 2).

The contract is deliberately runtime-neutral:

  bundle/
    manifest.json                     # sources/layers/filters metadata + compiled maplibre style
    sources/<name>/full.parquet       # full-resolution features
    sources/<name>/z<zoom>.parquet    # per-zoom simplified features

Geometry is stored as GeoJSON *text* (ST_AsGeoJSON) plus numeric bbox columns
(xmin/xmax/ymin/ymax) and centroid coordinates. That is the key Track-2 guarantee:
a consumer can viewport-cull with plain numeric SQL and render features WITHOUT the
DuckDB spatial extension. The only genuinely-geometric runtime op (clipping to a drawn
polygon) stays behind a per-runtime executor and is not needed to render the bundle.
"""

import enum
import json
import os
from typing import TYPE_CHECKING

import polars as pl

from map_package.map.config import ZOOM_SIMPLIFICATION_STEP

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection
    from map_package.map.sources.parquet_source import ParquetSource as DuckDBSource
    from map_package.map.layers.layer import Layer

BUNDLE_VERSION = 0

# Non-geometry columns that ST_AsGeoJSON / bbox / centroid replace or that are
# internal to geometry handling and should not be re-emitted as attributes.
_GEOM_COLUMNS = ("geom", "centroid")


# --------------------------------------------------------------------------------------
# JSON coercion
# --------------------------------------------------------------------------------------

def _jsonify(obj):
    """Recursively coerce scan/column metadata into JSON-serializable values.

    Handles the non-serializable state that currently lives on Source.columns:
    polars Series/DataFrame, numpy scalars, and (by omission) lambdas -- which are
    dropped by the callers because they are recomputable from min/max.
    """
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, enum.Enum):
        return _jsonify(obj.value)
    if isinstance(obj, dict):
        return {str(k): _jsonify(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_jsonify(v) for v in obj]
    if isinstance(obj, pl.Series):
        return [_jsonify(v) for v in obj.to_list()]
    if isinstance(obj, pl.DataFrame):
        # histograms etc: emit as a list of row dicts
        return [_jsonify(r) for r in obj.to_dicts()]
    # numpy scalars and other objects exposing .item()
    if hasattr(obj, "item"):
        try:
            return _jsonify(obj.item())
        except (ValueError, TypeError):
            pass
    # datetimes and anything else -> string, so serialization never hard-fails
    return str(obj)


def serialize_source_columns(columns: dict) -> dict:
    """Serialize Source.columns, dropping non-portable callables (normalize_mapping).

    normalize_mapping is a (x - min)/(max - min) lambda that any runtime can rebuild
    from the retained ``min``/``max``; shipping the closure would break JS consumers.
    """
    out = {}
    for col, meta in columns.items():
        out[col] = {k: _jsonify(v) for k, v in meta.items() if k != "normalize_mapping"}
    return out


# --------------------------------------------------------------------------------------
# Geometry export
# --------------------------------------------------------------------------------------

def _zoom_tables(con: "DuckDBPyConnection", name: str) -> list[int]:
    """Discover the per-zoom simplified tables that exist for ``name`` in schema 'zooms'."""
    rows = con.sql(
        """
        SELECT table_name FROM information_schema.tables
        WHERE table_schema = 'zooms'
        """
    ).fetchall()
    zooms = []
    prefix = name + "_"
    for (table_name,) in rows:
        if table_name.startswith(prefix):
            suffix = table_name[len(prefix):]
            if suffix.isdigit():
                zooms.append(int(suffix))
    return sorted(zooms)


def _export_table_parquet(con: "DuckDBPyConnection", table: str, out_path: str) -> int:
    """Write one geometry table to parquet in the portable IR schema.

    Geometry -> GeoJSON text; plus numeric bbox and centroid coords so the render path
    needs no spatial functions. Returns the row count written.
    """
    con.execute(
        f"""
        COPY (
            SELECT
                * EXCLUDE (geom, centroid),
                ST_AsGeoJSON(geom)  AS geometry,
                ST_XMin(geom)       AS xmin,
                ST_XMax(geom)       AS xmax,
                ST_YMin(geom)       AS ymin,
                ST_YMax(geom)       AS ymax,
                ST_X(centroid)      AS centroid_lng,
                ST_Y(centroid)      AS centroid_lat
            FROM {table}
            WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
        ) TO '{out_path}' (FORMAT PARQUET);
        """
    )
    return con.sql(f"SELECT COUNT(*) FROM read_parquet('{out_path}')").fetchone()[0]


def export_source_parquet(con: "DuckDBPyConnection", source: "DuckDBSource", sources_dir: str) -> dict:
    """Export a DuckDBSource's full + per-zoom tables to parquet. Returns manifest metadata."""
    src_dir = os.path.join(sources_dir, source.name)
    os.makedirs(src_dir, exist_ok=True)

    files: dict[str, dict] = {}

    full_path = os.path.join(src_dir, "full.parquet")
    files["full"] = {
        "path": os.path.relpath(full_path, sources_dir),
        "rows": _export_table_parquet(con, source.name, full_path),
    }

    zoom_levels = _zoom_tables(con, source.name)
    for zoom in zoom_levels:
        z_path = os.path.join(src_dir, f"z{zoom}.parquet")
        files[f"z{zoom}"] = {
            "path": os.path.relpath(z_path, sources_dir),
            "rows": _export_table_parquet(con, f"zooms.{source.name}_{zoom}", z_path),
        }

    return {
        "zoom": {
            "min_simplified": source.min_zoom_simplified,
            "max_simplified": source.max_zoom_simplified,
            "step": ZOOM_SIMPLIFICATION_STEP,
            "levels": zoom_levels,
        },
        "geometry_types": _jsonify(source.geometry_types),
        "proposed_layer_type": source.propose_layer_type(),
        "possible_layer_types": source.possible_layer_types(),
        "columns": serialize_source_columns(source.columns),
        "files": files,
    }


# --------------------------------------------------------------------------------------
# Layer / filter serialization  (compiled maplibre style is already portable JSON)
# --------------------------------------------------------------------------------------

def serialize_layer(layer: "Layer") -> dict:
    """Serialize a Layer: its config plus the *compiled* maplibre paint/layout.

    We ship the compiled expressions so a JS consumer never has to reimplement the
    pypalettes/matplotlib colormap logic; it just applies the style JSON.
    """
    maplibre = layer.to_maplibre()
    return {
        "name": layer.name,
        "source": layer.source.name,
        "type": _jsonify(layer.maplibre_layer_type),
        "use_centroid": layer.use_centroid,
        # portable config (colormap name, by-column, opacity) so a runtime CAN recompile
        "properties": {
            p: {"value": _jsonify(layer.properties[p]["value"]), "by": layer.properties[p]["by"]}
            for p in layer.properties
        },
        # compiled maplibre style, ready to apply as-is
        "paint": _jsonify(maplibre.paint) if getattr(maplibre, "paint", None) else None,
        "layout": _jsonify(maplibre.layout) if getattr(maplibre, "layout", None) else None,
    }


def serialize_filter(flt) -> dict:
    """Serialize a Filter: type/column/state + both compiled forms (maplibre expr + SQL)."""
    state = {}
    for attr in ("range_lower", "range_upper"):
        if hasattr(flt, attr):
            state[attr] = _jsonify(getattr(flt, attr))
    return {
        "name": flt.name,
        "source": flt.source.name,
        "column": flt.column,
        "type": getattr(flt, "filter_type", None),
        "state": state,
        "maplibre_expr": _jsonify(flt.to_maplibre_property()),
        "sql_condition": flt.to_sql_condition(),
    }


# --------------------------------------------------------------------------------------
# Top-level bundle writer
# --------------------------------------------------------------------------------------

def write_bundle(map_obj, path: str) -> str:
    """Serialize a Map to an IR bundle directory. Returns the bundle path.

    Only DuckDBSource-backed sources are exported for now; other source types are
    skipped with a note in the manifest (handled in later increments).
    """
    # Imported here to avoid a circular import (map.map imports very little at call time).
    # NOTE: legacy module - the source now spills its zoom tables to parquet and drops the
    # in-memory copies during construction, so this in-memory export path no longer works.
    from map_package.map.sources.parquet_source import ParquetSource as DuckDBSource

    os.makedirs(path, exist_ok=True)
    sources_dir = os.path.join(path, "sources")
    os.makedirs(sources_dir, exist_ok=True)

    manifest = {
        "version": BUNDLE_VERSION,
        "map": {"projection": "vertical-perspective"},
        "sources": {},
        "skipped_sources": {},
        "layers": [],
        "filters": [],
    }

    for name, source in map_obj.sources.items():
        if isinstance(source, DuckDBSource):
            src_meta = export_source_parquet(map_obj.duckdb_con, source, sources_dir)
            src_meta["selected_by"] = _selected_by(map_obj, name)
            manifest["sources"][name] = src_meta
        else:
            manifest["skipped_sources"][name] = type(source).__name__

    for source_name, layers in map_obj.layers.items():
        if source_name not in manifest["sources"]:
            continue
        for layer in layers.values():
            manifest["layers"].append(serialize_layer(layer))

    for source_name, filters in map_obj.filters.items():
        if source_name not in manifest["sources"]:
            continue
        for flt in filters.values():
            manifest["filters"].append(serialize_filter(flt))

    with open(os.path.join(path, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)

    return path


def _selected_by(map_obj, name: str) -> list[str]:
    modes = []
    if name in getattr(map_obj, "bound_selectable_sources", []):
        modes.append("bounds")
    if name in getattr(map_obj, "polygon_selectable_sources", []):
        modes.append("polygon")
    return modes
