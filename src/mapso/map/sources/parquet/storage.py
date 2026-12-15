"""
Storage: how tiles are written to and read from parquet.

- ``GeometryEncoding`` is the one thing that differed between the old ParquetSource and
  GeoParquetSource: whether geometry is persisted as WKB in a GEOMETRY column (standard
  GeoParquet, compact, interoperable - the default) or as GeoJSON text (no parse on the
  render read). Four SQL fragments each; everything else is shared.
- ``Bbox`` is the viewport predicate SQL that also remembers its numbers.
- ``StorageMixin`` holds the parquet write, the ``_read_sql`` choke point every read goes
  through (hive partitioning, remote URLs, viewport-chosen files all hook in here), and
  the zoom -> file mapping.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from mapso import config
from mapso.config import ZOOM_SIMPLIFICATION_STEP
from mapso.map.remote import join_url

# ---- geometry -> GeoJSON text for the browser -----------------------------------------

def geojson_sql(geom_expr: str) -> str:
    """SQL turning a GEOMETRY into the GeoJSON text the browser receives, with coordinates
    trimmed to config.GEOJSON_DECIMALS (ST_AsGeoJSON has no precision argument, so the
    surplus digits are cut from the text; truncation moves a point by < 10^-decimals deg)."""
    text = f"ST_AsGeoJSON({geom_expr})"
    if config.GEOJSON_DECIMALS is None:
        return text
    return rf"regexp_replace({text}, '(\.[0-9]{{{config.GEOJSON_DECIMALS}}})[0-9]+', '\1', 'g')"


# ---- geometry encodings -------------------------------------------------------------

@dataclass(frozen=True)
class GeometryEncoding:
    """How geometry is persisted in the tiles and read back.

    :param name: the ``storage=`` value that selects it ('geoparquet' / 'parquet').
    :param stored_geom_expr: SELECT fragment writing the geometry column(s).
    :param read_projection: the render read's projection - must yield a ``geometry``
        GeoJSON-text column plus centroid_lng/centroid_lat, minus the bbox helpers.
    :param geom_read_expr: a GEOMETRY-typed expression over the stored columns (for the
        re-aggregation's ST_Union_Agg).
    :param selection_projection: the selection read's projection - real ``geom`` and
        ``centroid`` GEOMETRY columns rebuilt from storage.
    :param geom_projection: like ``read_projection`` but yielding a real GEOMETRY ``geom``
        in place of the GeoJSON text (the vector-tile read encodes from it).
    """
    name: str
    stored_geom_expr: str
    read_projection: str
    geom_read_expr: str
    selection_projection: str
    geom_projection: str


WKB = GeometryEncoding(
    name="geoparquet",
    stored_geom_expr="geom",
    read_projection=f"* EXCLUDE (geom, xmin, xmax, ymin, ymax), {geojson_sql('geom')} AS geometry",
    geom_read_expr="geom",
    selection_projection=("* EXCLUDE (xmin, xmax, ymin, ymax, centroid_lng, centroid_lat), "
                          "ST_Point(centroid_lng, centroid_lat) AS centroid"),
    geom_projection="* EXCLUDE (xmin, xmax, ymin, ymax)",
)

GEOJSON_TEXT = GeometryEncoding(
    name="parquet",
    stored_geom_expr="ST_AsGeoJSON(geom) AS geometry",
    read_projection="* EXCLUDE (xmin, xmax, ymin, ymax)",
    geom_read_expr="ST_GeomFromGeoJSON(geometry)",
    selection_projection=("* EXCLUDE (geometry, xmin, xmax, ymin, ymax, centroid_lng, centroid_lat), "
                          "ST_GeomFromGeoJSON(geometry) AS geom, "
                          "ST_Point(centroid_lng, centroid_lat) AS centroid"),
    geom_projection="* EXCLUDE (geometry, xmin, xmax, ymin, ymax), ST_GeomFromGeoJSON(geometry) AS geom",
)

ENCODINGS: dict[str, GeometryEncoding] = {e.name: e for e in (WKB, GEOJSON_TEXT)}
DEFAULT_ENCODING = WKB


def resolve_encoding(storage) -> GeometryEncoding:
    """A GeometryEncoding from a ``storage=`` value (an encoding, its name, or 'auto')."""
    if isinstance(storage, GeometryEncoding):
        return storage
    if storage in (None, "auto"):
        return DEFAULT_ENCODING
    try:
        return ENCODINGS[storage]
    except KeyError:
        raise ValueError(
            f"unknown storage {storage!r}; expected one of {sorted(ENCODINGS)} or 'auto'"
        ) from None


# ---- the viewport predicate -----------------------------------------------------------

class Bbox(str):
    """The viewport predicate SQL, carrying the numbers that produced it.

    This IS the plain SQL string every caller already passes around (`plan_render(zoom,
    bbox, ...)`, `build_relation(..., bbox, ...)`), so nothing downstream changes. It just
    also remembers the viewport, so a source whose storage is chosen PER VIEWPORT - e.g.
    the Overture source, which picks which remote part files to read - can recover the
    numbers instead of parsing them back out of SQL.
    """

    def __new__(cls, sql: str, west: float, south: float, east: float, north: float):
        obj = super().__new__(cls, sql)
        obj.west, obj.south, obj.east, obj.north = west, south, east, north
        return obj

    @property
    def numbers(self) -> tuple[float, float, float, float]:
        return (self.west, self.south, self.east, self.north)


def bbox_sql_from_numbers(west, south, east, north) -> Bbox:
    """A numeric bbox predicate over the stored xmin/xmax/ymin/ymax columns."""
    return Bbox(
        f"xmax >= {west} AND xmin <= {east} AND ymax >= {south} AND ymin <= {north}",
        west, south, east, north,
    )


# ---- the mixin --------------------------------------------------------------------------

class StorageMixin:
    """Parquet write/read and the zoom -> file mapping.

    Expects on ``self``: ``name``, ``con``, ``layout`` (SourceLayout), ``_encoding``,
    ``_partition_columns``, ``_parquet_url``, ``_src_dir``.
    """

    # ---- reads ----------------------------------------------------------------------

    def _read_sql(self, path: str, bbox: Bbox | None = None) -> str:
        """
        A FROM fragment reading the parquet at `path` (a single file, or a partition glob).
        For partitioned sources the partition columns are restored from the {col}={value}
        directory names via DuckDB hive partitioning, pinned to their original types with
        hive_types - so the read schema matches the unpartitioned build exactly, and a
        WHERE on a partition column prunes to that partition's files.

        `bbox` is the viewport this read serves, when the caller knows it. Local storage
        ignores it (the WHERE clause already prunes row groups), but a source whose files
        are chosen per viewport overrides this to narrow the read itself - see
        OvertureSource, which uses it to pick 2 remote part files out of 512.
        """
        if not self._partition_columns:
            return f"read_parquet('{path}')"
        hive_types = ", ".join(
            f"'{c}': '{self.layout.partition_types[c]}'" for c in self._partition_columns
        )
        return f"read_parquet('{path}', hive_types={{{hive_types}}})"

    def _viewport_numbers(self, bounds_wkt: str):
        """The viewport envelope as plain (x0, x1, y0, y1), kept numeric so the parquet scan
        stays numeric and row-group pruning can kick in. Parsed in Python, not with
        ST_GeomFromText: a tile set renders without the spatial extension."""
        from mapso.map.helpers import wkt_envelope  # (here: helpers imports mapso.map)

        west, south, east, north = wkt_envelope(bounds_wkt)
        return west, east, south, north

    def bbox_sql(self, bounds_wkt: str) -> Bbox:
        """A numeric bbox predicate over the stored xmin/xmax/ymin/ymax columns, from a WKT."""
        x0, x1, y0, y1 = self._viewport_numbers(bounds_wkt)
        return bbox_sql_from_numbers(x0, y0, x1, y1)

    bbox_sql_from_numbers = staticmethod(bbox_sql_from_numbers)

    # ---- writes ---------------------------------------------------------------------

    def _write_parquet(self, table: str, path: str):
        # Rows are written in HILBERT order of their bbox centre (over the file's own
        # extent), so parquet row-group min/max on the bbox columns are tight in BOTH axes:
        # that is what lets a viewport query skip row groups instead of full-scanning, and
        # what keeps a range read over HTTP (a URL tile set) to a few row groups. The old
        # ORDER BY lat, lon made each row group a latitude band spanning the dataset's whole
        # width - a city viewport over Benelux roads z12 still read most of a band.
        # Row groups are small (config.PARQUET_ROW_GROUP_SIZE) for the same reason.
        # The bbox centre is the point itself for a point; it is also where the cascade
        # places lines/polygons. Partition columns are hive metadata (they live in the
        # directory names), so they are excluded from the file contents - the read
        # restores them from the paths.
        exclude = ", ".join('"' + c + '"' for c in ["geom", "centroid", *self._partition_columns])
        self.con.execute(f"""
            COPY (
                WITH stored AS (
                    SELECT
                        * EXCLUDE ({exclude}),
                        {self._encoding.stored_geom_expr},
                        ST_XMin(geom) AS xmin, ST_XMax(geom) AS xmax,
                        ST_YMin(geom) AS ymin, ST_YMax(geom) AS ymax,
                        ST_X(centroid) AS centroid_lng, ST_Y(centroid) AS centroid_lat
                    FROM {table}
                    WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                ),
                extent AS (
                    SELECT {{'min_x': min(xmin), 'min_y': min(ymin),
                             'max_x': max(xmax), 'max_y': max(ymax)}}::BOX_2D AS box
                    FROM stored
                )
                SELECT stored.* FROM stored, extent
                ORDER BY ST_Hilbert((xmin + xmax) / 2, (ymin + ymax) / 2, extent.box)
            ) TO '{path}' (FORMAT PARQUET, ROW_GROUP_SIZE {config.PARQUET_ROW_GROUP_SIZE});
        """)

    def _partition_dir(self, spec: dict) -> str:
        return os.path.join(self._src_dir, *[f"{c}={spec[c]}" for c in self._partition_columns])

    def _partition_glob(self, fname: str) -> str:
        """The read pattern covering every partition's `fname` (hive-style {col}=* dirs)."""
        if self._parquet_url is not None:
            return join_url(self._parquet_url, *["*"] * len(self._partition_columns), fname)
        return os.path.join(self._src_dir, *["*"] * len(self._partition_columns), fname)

    def _tile_files(self, zoom_levels: list[int]) -> dict:
        """The {key: path} map for a build's files: partition globs when partitioned, a
        single file per level otherwise; local paths or the remote URL."""
        if self._partition_columns:
            files = {"full": self._partition_glob("full.parquet")}
            files.update({z: self._partition_glob(f"z{z}.parquet") for z in zoom_levels})
            return files
        base = self._parquet_url if self._parquet_url is not None else self._src_dir
        join = join_url if self._parquet_url is not None else os.path.join
        files = {"full": join(base, "full.parquet")}
        files.update({z: join(base, f"z{z}.parquet") for z in zoom_levels})
        return files

    # ---- zoom -> file ---------------------------------------------------------------

    def _is_full_res(self, zoom: int | float) -> bool:
        """True when this zoom renders the full-resolution parquet (no simplified table)."""
        layout = self.layout
        return (layout.max_zoom_simplified == 0 or zoom > layout.max_zoom_simplified
                or not layout.zoom_levels)

    def _matched_zoom_level(self, zoom: int | float) -> int:
        """The tile zoom level a render at `zoom` reads (the finest tile appropriate to the
        map zoom); -1 when there are no simplified tiles, or one past the finest level when
        the zoom renders full-resolution data."""
        levels = self.layout.zoom_levels
        if not levels:
            return -1
        if self._is_full_res(zoom):
            return max(levels) + 1
        target = max((int(zoom) // ZOOM_SIMPLIFICATION_STEP) * ZOOM_SIMPLIFICATION_STEP,
                     self.layout.min_zoom_simplified)
        available = [z for z in levels if z <= target] or levels
        return max(available)

    def matched_zoom_level(self, zoom: int | float) -> int:
        """Public view of _matched_zoom_level: which render file (tile level) a render at
        `zoom` uses. The view-update cache compares two zooms with this to decide whether
        a zoom change actually changes the data fetched."""
        return self._matched_zoom_level(zoom)

    def _parquet_for_zoom(self, zoom: int | float) -> str:
        if self._is_full_res(zoom):
            return self.layout.parquet_files["full"]
        return self.layout.parquet_files[self._matched_zoom_level(zoom)]

    def path_for_zoom(self, zoom: int | float) -> tuple[str, bool]:
        """(path, is_raw) the zoom-matched render would use, without a feature-budget walk."""
        return self._parquet_for_zoom(zoom), self._is_full_res(zoom)

    def renders_coarsest_tile(self, zoom: int | float) -> bool:
        """
        True when a render at `zoom` reads the coarsest (most aggregated) tile - whose
        features cover the whole world, so the map can hold that whole-world dataset on the
        layer once instead of re-fetching per viewport. False for full-resolution zooms and
        for sources with no aggregated tiles (there, the 'whole world' is the full dataset).
        """
        levels = self.layout.zoom_levels
        if not levels or self._is_full_res(zoom):
            return False
        return self._matched_zoom_level(zoom) == min(levels)

    def describe_zoom_regime(self, zoom: int | float) -> str:
        """A human-readable description of what a render at `zoom` would read (for
        _debug_summary)."""
        levels = self.layout.zoom_levels
        if not levels:
            return "full-res parquet (no aggregated tiles)"
        if self._is_full_res(zoom):
            return f"full-res parquet (past simplified levels, max z{max(levels)})"
        level = self._matched_zoom_level(zoom)
        if level == min(levels):
            return f"coarsest tile z{level} (whole world)"
        return f"aggregated tile z{level}"
