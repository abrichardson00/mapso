"""
ParquetSource: the single, unified map data source.

One source, one code path, for ALL geometry types (points, lines, polygons, and mixed):

- **Parquet-only storage.** Tables are built in an in-memory DuckDB, each zoom is spilled
  to spatially-sorted parquet, and the in-memory tables are dropped. Reads stream from
  parquet with numeric bbox row-group pruning (rows sorted by location, so DuckDB skips
  row groups outside the viewport). This is also the path that a future http-range /
  remote parquet source plugs into.

- **Cube-style aggregation that KEEPS geometry type.** Each per-zoom table groups features
  by (spatial bin x low-cardinality DIMENSION columns x geometry-type family). Every
  feature is assigned to a bin by its centroid, so the binning works identically for
  points, lines and polygons. Each group is reduced to ONE representative geometry, chosen
  per family: a count-weighted POINT for points, ST_Simplify(ST_Union_Agg(...)) for lines
  and polygons (with an envelope fallback if a polygon collapses at coarse zoom). Grouping
  by geometry family means a mixed bin yields one row per type instead of unioning unlike
  geometries into a GEOMETRYCOLLECTION, so a fill / line / circle layer each still has
  something to draw at every zoom (the old cube collapsed everything to points).

- **Exact filtering on aggregated views for dimensions.** Because the dimension columns are
  GROUP BY keys, filtering a zoomed-out view on a dimension is exact: the matching rows
  survive and render directly, carrying the correct per-(bin x dimension) count -- no
  re-aggregation needed. Low-cardinality categoricals and (bucketed) timestamps are
  auto-classified as dimensions; higher-cardinality numerics become measures (mean + sum),
  everything else a representative passthrough value.

- **Filter-ANY-column guarantee (the selective-filter fallback).** Arbitrary columns (e.g.
  a unique id) can't be dimensions, so they can't be recovered from a pre-aggregated bin.
  Instead, when a filter is active and matches FEW features in the current viewport,
  get_data reads the ACTUAL matching features from the full-resolution parquet rather than
  the aggregated tiles. A filter that narrows to a single id makes the result tiny, so it
  is rendered exactly -- at any zoom, even fully zoomed out. Aggregation is thus purely an
  optimisation for the wide / unfiltered case; a selective filter always shows real data.

- **Optional partitioned build (add_data(partitions=[...])).** For large inputs the build
  can run one partition at a time: the data is filtered to a single (col1=v1, col2=v2, ...)
  combination, run through the SAME cascade with the GLOBAL zoom plan and column
  classification, and written to its own hive directory
  {parquet_dir}/{name}/{col1}={v1}/{col2}={v2}/ (full.parquet, z4.parquet, ...), then
  dropped before the next partition - so peak build memory is the largest partition plus
  its cascade, not the whole dataset. Partition columns are hive metadata: they are NOT
  in the file contents, and reads restore them from the directory names via DuckDB hive
  partitioning (hive_types pins their original types), which also prunes to the
  directories matching a filter on a partition column. Because partition columns are
  forced to be dimensions (part of the tile group key), tile groups never collide across
  partitions: the union of the partition files is exactly the unpartitioned build, and
  everything downstream (filters, selection, render cache) is unchanged.
"""

import json
import os
import shutil
import tempfile
import time

import pandas as pd
import polars as pl
from duckdb import DuckDBPyConnection, DuckDBPyRelation
from maplibre.sources import GeoJSONSource

from mapso.config import (
    DUCKDB_NUMERIC_TYPES, DUCKDB_TIMESTAMP_TYPES, ZOOM_SIMPLIFICATION_STEP,
)
from mapso.map.config import MIN_ZOOM_SIMPLIFIED
from mapso.map.helpers import GLOBAL_MAP_BOUNDS_WKT
from mapso.map.partitions import validate_partitions
from mapso.map.preprocess import preprocess_df
from mapso.simplification import (
    DEFAULT_POLICY, SimplificationPolicy, ZoomPlan, deepen_max_zoom,
)
from mapso.simplification.backends.duckdb import DuckDBBackend
from mapso.simplification.base import FAMILIES
from mapso.map.sources.source import Source
from mapso.logs import LOGGER

# finest -> coarsest; a timestamp dimension is truncated to the finest granularity that
# keeps the bucket count within the cardinality budget, so time filtering an aggregated
# view is exact to that granularity.
_TIME_GRANULARITIES = ("second", "minute", "hour", "day", "month", "year")

# geometry-derived / internal columns, never dimensions or measures.
_RESERVED_COLUMNS = {"geom", "centroid", "area", "geom_type", "geom_family", "n_geoms_aggregated",
                     "lon_bin", "lat_bin"}


def _json_safe(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


class ParquetSource(Source):
    """The unified parquet-backed, geometry-aware, cube-aggregating map source."""

    # A filter matching at most this many features in the viewport is rendered exactly from
    # the full-resolution parquet instead of the aggregated tiles (see get_data).
    FULL_RES_FALLBACK_MAX_ROWS = 20_000

    # Hard cap on features returned per viewport: get_data steps to a coarser tile until the
    # count is under this, so a dense viewport can never dump the whole raw dataset at the
    # browser (the crash/slowness cause). The dominant knob for render performance.
    RENDER_FEATURE_BUDGET = 75_000

    # Clustering deepening (see _deepen_for_clustering): if the densest bin at the policy's
    # max zoom holds more than this, push the max zoom deeper, up to the cap.
    DENSE_BIN_TARGET = 8
    MAX_ZOOM_CAP = 16

    def __init__(
        self,
        name: str,
        con: DuckDBPyConnection,
        df: pl.DataFrame | pd.DataFrame,
        dimensions: list[str] = None,
        dimension_max_cardinality: int = 50,
        parquet_dir: str = None,
        persist_parquet_files: bool = False,
        parse_dates: dict = None,
        simplification: SimplificationPolicy = None,
        partitions: list[str] = None,
    ):
        super().__init__(name)
        self.con = con
        self._parse_dates = parse_dates or {}
        self._policy = simplification or DEFAULT_POLICY()
        self._backend = DuckDBBackend(con)

        # column classification (dimensions / measures / passthrough)
        self._dimensions_override = dimensions
        self._dimension_max_cardinality = dimension_max_cardinality
        self._dimensions: list[str] = []
        self._measures: list[str] = []
        self._passthrough: list[str] = []
        self._time_bucket: dict[str, str] = {}  # timestamp dimension -> truncation granularity

        # parquet storage: by default a throwaway temp dir (never cleaned up); with
        # persist_parquet_files the tiles land in ./temp/{name}/ so they can be inspected.
        if parquet_dir is not None:
            self._parquet_dir = parquet_dir
        elif persist_parquet_files:
            self._parquet_dir = os.path.join("temp")
        else:
            self._parquet_dir = tempfile.mkdtemp(prefix=f"mapsrc_{name}_")
        self._src_dir = os.path.join(self._parquet_dir, self.name)
        self._parquet_files: dict = {}
        self._zoom_levels: list[int] = []

        # partitioning (see mapso.map.partitions): when set, the build runs one partition
        # at a time and writes hive-style {col}={value} directories under _src_dir.
        self._partition_columns: list[str] = []
        self._partition_specs: list[dict] = []  # existing (col -> value) combinations
        self._partition_types: dict[str, str] = {}  # partition col -> DuckDB type (hive_types)
        self._preprocessed: pl.DataFrame | None = None
        if partitions:
            self._preprocessed = preprocess_df(df)
            self._partition_columns = list(partitions)
            # validates columns/nulls/cardinality/path-safe values; returns the existing
            # (col -> value) combinations, one per partition directory
            self._partition_specs = validate_partitions(
                self._preprocessed, self._partition_columns,
                self._dimension_max_cardinality, _RESERVED_COLUMNS,
            )

        # build in-memory -> scan -> spill to parquet -> drop in-memory -> render
        t_start = time.perf_counter()
        steps: list[tuple[str, float]] = []

        def _timed(label: str, fn):
            t = time.perf_counter()
            fn()
            dt = time.perf_counter() - t
            steps.append((label, dt))
            LOGGER.info("%s: %-28s %8.3fs", self.name, label, dt)

        self._cleanup_existing_tables()
        _timed("base table (WKT->geom, index)", lambda: self._add_data(df))
        _timed("scan data (zoom plan)", self._scan_data)
        _timed("classify columns", self._classify_columns)
        if self._partition_columns:
            # the global table has done its job (zoom plan + classification); drop it so
            # the per-partition builds peak at one partition + its cascade, not the whole
            # dataset + its cascade
            _timed("drop global base table", self._drop_tables)
            _timed("partitioned build", self._build_partitions)
        else:
            _timed("simplified tables (cascade)", self._generate_simplified_tables)
            _timed("export parquet", self._export_parquet)
        _timed("column scan (stats)", self.scan_columns)
        _timed("drop in-memory tables", self._drop_tables)
        _timed("initial render", self._setup_render)
        LOGGER.info(
            "%s: build total %.3fs | slowest: %s",
            self.name, time.perf_counter() - t_start,
            "  ".join(f"{label}={dt:.3f}s" for label, dt in sorted(steps, key=lambda s: -s[1])[:3]),
        )

    # ---- build: base table -------------------------------------------------------

    def _cleanup_existing_tables(self):
        self.con.execute(f"DROP TABLE IF EXISTS {self.name};")
        existing = self.con.sql("""
            SELECT table_name FROM information_schema.tables WHERE table_schema = 'zooms'
        """).fetchall()
        for (table_name,) in existing:
            suffix = table_name[len(self.name) + 1:]
            if table_name.startswith(self.name + "_") and suffix.isdigit():
                self.con.execute(f"DROP TABLE IF EXISTS zooms.{table_name};")

    def _add_data(self, df: pl.DataFrame):
        df_preprocessed = preprocess_df(df)
        LOGGER.debug("preprocessed columns: %s", df_preprocessed.columns)
        self._create_base_table(df_preprocessed)

    def _create_base_table(self, df_preprocessed: pl.DataFrame, index: bool = True):
        """Create the `{name}` base table from a preprocessed polars frame (WKT -> real
        geometry + derived columns). The per-partition builds reuse this with the same
        table name, one partition at a time (no RTREE index - nothing queries it spatially
        before the parquet export)."""
        t = time.perf_counter()
        self.con.execute(f"""
            CREATE TABLE {self.name} AS (
                WITH geom_table AS (
                    SELECT * EXCLUDE geom, ST_GeomFromText(geom) AS geom FROM df_preprocessed
                )
                SELECT
                    *,
                    ST_Centroid(geom) AS centroid,
                    ST_Area_Spheroid(geom) AS area,
                    1 AS n_geoms_aggregated,
                    CAST(ST_GeometryType(geom) AS VARCHAR) AS geom_type
                FROM geom_table
            );""")
        n = self.con.sql(f"SELECT COUNT(*) FROM {self.name}").fetchone()[0]
        LOGGER.debug("%s: base table created %.3fs (%s rows)", self.name,
                     time.perf_counter() - t, f"{n:,}")
        # normalise before indexing: ALTER COLUMN is blocked while an index exists
        t = time.perf_counter()
        self._normalize_date_strings()
        LOGGER.debug("%s: date normalisation %.3fs", self.name, time.perf_counter() - t)
        if index:
            t = time.perf_counter()
            self.con.execute(f"CREATE INDEX {self.name}_idx ON {self.name} USING RTREE (geom);")
            LOGGER.debug("%s: rtree index %.3fs", self.name, time.perf_counter() - t)

    def _normalize_date_strings(self):
        """
        Cast VARCHAR columns holding ISO-8601 dates/timestamps to real TIMESTAMP so they get
        range/time handling instead of being treated as categories. Only unambiguous ISO
        strings are auto-converted; ambiguous formats (e.g. dd/mm/yyyy) must be given
        explicitly via add_data(parse_dates=...).
        """
        for col, fmt in self._parse_dates.items():
            q = f'"{col}"'
            self.con.execute(
                f"ALTER TABLE {self.name} ALTER COLUMN {q} SET DATA TYPE TIMESTAMP USING strptime({q}, '{fmt}')"
            )
            LOGGER.debug("parsed column %s with format %s", col, fmt)

        described = self.con.sql(f"DESCRIBE {self.name}").pl()
        for row in described.iter_rows(named=True):
            col, dtype = row["column_name"], row["column_type"]
            if dtype != "VARCHAR":
                continue
            q = f'"{col}"'
            non_null, iso = self.con.sql(f"""
                SELECT
                    COUNT(*) FILTER (WHERE {q} IS NOT NULL),
                    COUNT(*) FILTER (
                        WHERE strpos({q}, '-') > 0 AND length({q}) >= 8
                          AND try_cast({q} AS TIMESTAMP) IS NOT NULL
                    )
                FROM {self.name}
            """).fetchone()
            if non_null and iso == non_null:
                self.con.execute(
                    f"ALTER TABLE {self.name} ALTER COLUMN {q} SET DATA TYPE TIMESTAMP USING try_cast({q} AS TIMESTAMP)"
                )
                LOGGER.debug("cast ISO date-string column %s to TIMESTAMP", col)

    def _scan_data(self):
        """One-time scan feeding the simplification policy its per-zoom plan."""
        stats = self._backend.scan_stats(self.name)
        self.is_point_like = stats.is_point_like
        self._plan = self._policy.plan(stats)
        self.min_zoom_simplified = self._plan.min_zoom
        self.max_zoom_simplified = self._plan.max_zoom
        if self._plan.deepen_for_clustering:
            self._deepen_for_clustering()
        # MIN_ZOOM_SIMPLIFIED is the pyramid floor: below it a zoom would render the
        # coarsest tile anyway, so start the pre-simplified tiles there. Applied only when
        # the (deepened) pyramid reaches the floor - a shallower pyramid keeps its own
        # start, since there is no tile at the floor to start from.
        if self.max_zoom_simplified >= MIN_ZOOM_SIMPLIFIED:
            self.min_zoom_simplified = max(self.min_zoom_simplified, MIN_ZOOM_SIMPLIFIED)

    def _deepen_for_clustering(self):
        """
        The policy's max zoom is driven by the dataset's AVERAGE spatial density, which is
        far too shallow for CLUSTERED data (a dense city looks sparse averaged over the
        globe): past that zoom get_data falls back to raw, so a dense viewport can dump
        hundreds of thousands of features at the browser. Here we look at the DENSEST bin at
        the policy's chosen max zoom; if it still holds many more than a target, we push the
        max zoom deeper (so tiles keep binning the dense regions) - capped, and only when the
        clustering actually warrants it (sparse data measures ~1 per bin -> no change).
        """
        if self.max_zoom_simplified >= self.MAX_ZOOM_CAP:
            return
        z = self.max_zoom_simplified
        bin_lengths = {f: self._bin_length(z, f) for f in FAMILIES}
        t = time.perf_counter()
        max_per_bin = self._backend.densest_bin(self.name, bin_lengths)
        LOGGER.debug("%s: densest-bin scan (z%s) %.3fs", self.name, z, time.perf_counter() - t)
        new_max = deepen_max_zoom(self.max_zoom_simplified, max_per_bin,
                                  self.DENSE_BIN_TARGET, self.MAX_ZOOM_CAP)
        if new_max != self.max_zoom_simplified:
            LOGGER.debug("deepened max_zoom_simplified to %s (densest bin held %s)",
                         new_max, max_per_bin)
        self.max_zoom_simplified = new_max

    def _bin_length(self, zoom: int | float, family: str = "POINT") -> float:
        return self._plan.bin_length(zoom, family)

    # ---- build: column classification (dimensions / measures / passthrough) -------

    def _choose_time_granularity(self, col: str) -> str:
        """Finest truncation whose distinct bucket count fits the cardinality budget."""
        for gran in _TIME_GRANULARITIES:
            n = self.con.sql(
                f"SELECT COUNT(DISTINCT date_trunc('{gran}', {col})) FROM {self.name}"
            ).fetchone()[0]
            if n <= self._dimension_max_cardinality:
                return gran
        return "year"

    def _classify_columns(self):
        described = self.con.sql(f"DESCRIBE {self.name}").pl()
        if self._partition_columns:
            # the hive read restores partition columns from the directory names; pin them
            # to their real (post date-normalisation) types so the read schema matches the
            # unpartitioned build
            self._partition_types = {row["column_name"]: row["column_type"]
                                     for row in described.iter_rows(named=True)
                                     if row["column_name"] in self._partition_columns}
        dims, measures, passthrough = [], [], []
        for row in described.iter_rows(named=True):
            col, dtype = row["column_name"], row["column_type"]
            if col in _RESERVED_COLUMNS:
                continue
            is_time = dtype in DUCKDB_TIMESTAMP_TYPES

            if self._dimensions_override is not None:
                if col in self._dimensions_override:
                    dims.append(col)
                    if is_time:
                        self._time_bucket[col] = self._choose_time_granularity(col)
                elif dtype in DUCKDB_NUMERIC_TYPES:
                    measures.append(col)
                else:
                    passthrough.append(col)
                continue

            # auto: timestamps become bucketed dimensions so time filtering stays exact
            if is_time:
                dims.append(col)
                self._time_bucket[col] = self._choose_time_granularity(col)
                continue

            n_distinct = self.con.sql(f"SELECT COUNT(DISTINCT {col}) FROM {self.name}").fetchone()[0]
            if n_distinct <= self._dimension_max_cardinality:
                dims.append(col)
            elif dtype in DUCKDB_NUMERIC_TYPES:
                measures.append(col)
            else:
                passthrough.append(col)

        # partition columns are FORCED to be dimensions: with the partition value in the
        # tile group key, groups can never collide across partitions, so a plain union of
        # the partition files equals the unpartitioned build, and filtering on a partition
        # column stays exact on aggregated views (and prunes to that partition's files)
        for c in self._partition_columns:
            if c in measures:
                measures.remove(c)
            if c in passthrough:
                passthrough.remove(c)
            if c not in dims:
                dims.append(c)

        self._dimensions, self._measures, self._passthrough = dims, measures, passthrough
        LOGGER.debug("dims=%s measures=%s passthrough=%s time_bucket=%s",
                     dims, measures, passthrough, self._time_bucket)

    # ---- build: per-zoom simplified tables ---------------------------------------

    def _generate_simplified_tables(self):
        """The per-zoom cascade, executed by the compute backend (DuckDB SQL today). Runs on
        the FINALISED zoom range - after clustering deepening and the pyramid floor - with
        the policy's per-zoom bin/tolerance functions."""
        plan = ZoomPlan(self.min_zoom_simplified, self.max_zoom_simplified,
                        self._plan.bin_length, self._plan.simplify_tolerance,
                        self._plan.max_features_per_bin)
        self._backend.build_zoom_tables(
            self.name, plan, self._dimensions, self._measures,
            self._passthrough, self._time_bucket,
        )

    # ---- build: partitioned (one partition at a time) -----------------------------

    def _build_partitions(self):
        """
        The partitioned build: the global base table is already dropped; here each
        partition's rows are filtered out of the input frame, run through the SAME cascade
        (global zoom range, global column classification - so every partition gets an
        identical schema and the same zoom levels), written to its own hive directory, and
        dropped before the next partition. Peak memory is one partition + its cascade, not
        the whole dataset + its cascade.
        """
        # a re-add may use different partition columns than before: stale {col}={value}
        # dirs would otherwise be swept in by the partition globs
        shutil.rmtree(self._src_dir, ignore_errors=True)
        t_all = time.perf_counter()
        for i, spec in enumerate(self._partition_specs):
            t = time.perf_counter()
            sub = self._preprocessed
            for c in self._partition_columns:
                sub = sub.filter(pl.col(c) == spec[c])
            part_dir = self._partition_dir(spec)
            os.makedirs(part_dir, exist_ok=True)

            self._create_base_table(sub, index=False)
            n_rows = self.con.sql(f"SELECT COUNT(*) FROM {self.name}").fetchone()[0]
            self._generate_simplified_tables()

            if i == 0:
                # the zoom set is identical for every partition (global plan); the read
                # globs cover all partitions at once
                self._zoom_levels = self._discover_zoom_levels()
                self._parquet_files = {"full": self._partition_glob("full.parquet")}
                self._parquet_files.update(
                    {z: self._partition_glob(f"z{z}.parquet") for z in self._zoom_levels}
                )

            self._write_parquet(self.name, os.path.join(part_dir, "full.parquet"))
            for zoom in self._zoom_levels:
                self._write_parquet(
                    f"zooms.{self.name}_{zoom}", os.path.join(part_dir, f"z{zoom}.parquet")
                )
            self._drop_tables()
            LOGGER.info("%s:   partition %s built (%s rows) in %.3fs", self.name,
                        "/".join(f"{c}={spec[c]}" for c in self._partition_columns),
                        f"{n_rows:,}", time.perf_counter() - t)
        LOGGER.info("%s: %d partition(s) built in %.3fs", self.name,
                    len(self._partition_specs), time.perf_counter() - t_all)
        # nothing after the build needs the full frame again (partition filtering is done)
        self._preprocessed = None

    def _partition_dir(self, spec: dict) -> str:
        return os.path.join(self._src_dir, *[f"{c}={spec[c]}" for c in self._partition_columns])

    def _partition_glob(self, fname: str) -> str:
        """The read pattern covering every partition's `fname` (hive-style {col}=* dirs)."""
        return os.path.join(self._src_dir, *["*"] * len(self._partition_columns), fname)

    def _read_sql(self, path: str) -> str:
        """
        A FROM fragment reading the parquet at `path` (a single file, or a partition glob).
        For partitioned sources the partition columns are restored from the {col}={value}
        directory names via DuckDB hive partitioning, pinned to their original types with
        hive_types - so the read schema matches the unpartitioned build exactly, and a
        WHERE on a partition column prunes to that partition's files.
        """
        if not self._partition_columns:
            return f"read_parquet('{path}')"
        hive_types = ", ".join(
            f"'{c}': '{self._partition_types[c]}'" for c in self._partition_columns
        )
        return f"read_parquet('{path}', hive_types={{{hive_types}}})"

    # ---- build: column scan (min/max, histograms, default filter types) ----------

    # storage-internal columns of the exported parquet (geometry encoding + bbox/centroid
    # helpers); never surfaced as filterable/data columns
    _SCAN_SKIP_COLUMNS = {"geometry", "geom", "xmin", "xmax", "ymin", "ymax",
                          "centroid_lng", "centroid_lat"}

    def scan_columns(self):
        """Populate self.columns with per-column metadata layers use for data-driven
        colour/size and for inferring default filter types. For partitioned sources the
        in-memory tables are gone by this point, so the stats come from the exported
        parquet - exactly what the read path sees."""
        if self._partition_columns:
            base_src = self._read_sql(self._parquet_files["full"])
            tile_src = (self._read_sql(self._parquet_files[self.min_zoom_simplified])
                        if self.max_zoom_simplified > 0 else None)
            describe_sql = f"DESCRIBE SELECT * FROM {base_src}"
            skip_columns = self._SCAN_SKIP_COLUMNS
        else:
            base_src = self.name
            tile_src = (f"zooms.{self.name}_{self.min_zoom_simplified}"
                        if self.max_zoom_simplified > 0 else None)
            describe_sql = f"DESCRIBE {self.name}"
            skip_columns = set()

        table_columns = (
            self.con.sql(describe_sql).pl()[["column_name", "column_type"]]
            .rename({"column_type": "data_type"})
        )
        for row in table_columns.iter_rows(named=True):
            col = row["column_name"]
            if col in skip_columns:
                continue
            self.columns[col] = {}
            if row["data_type"] == "VARCHAR":
                self.columns[col]["data_type"] = row["data_type"]
                distinct_vals = self.con.sql(
                    f"SELECT DISTINCT {col} FROM {base_src} WHERE {col} IS NOT NULL ORDER BY {col}"
                ).pl()[col]
                if len(distinct_vals) <= 500:
                    self.columns[col]["distinct_values"] = distinct_vals
                    self.columns[col]["colormap"] = {
                        distinct_vals[i]: i / len(distinct_vals) for i in range(len(distinct_vals))
                    }
                    self.columns[col]["default_filter_type"] = "multiselect"
                else:
                    self.columns[col]["default_filter_type"] = "equals"

            if row["data_type"] in DUCKDB_NUMERIC_TYPES or row["data_type"] in DUCKDB_TIMESTAMP_TYPES:
                is_timestamp = row["data_type"] in DUCKDB_TIMESTAMP_TYPES
                self.columns[col]["data_type"] = row["data_type"]
                not_null = f"{col} IS NOT NULL" if is_timestamp else f"(NOT isnan({col})) AND ({col} IS NOT NULL)"

                if col in self._partition_columns:
                    # DuckDB 1.5.5 has an internal error (MIN/MAX over a hive-restored
                    # timestamp column, single-file glob) - and a partition column's min/max
                    # is exactly the min/max of its partition values, which we already hold
                    min_value = min(spec[col] for spec in self._partition_specs)
                    max_value = max(spec[col] for spec in self._partition_specs)
                    self.columns[col]["min"] = min_value
                    self.columns[col]["max"] = max_value
                    # histogram = the per-partition counts (GROUP BY works; a partition
                    # column has at most dimension_max_cardinality values)
                    self.columns[col]["histogram"] = self.con.sql(
                        f"SELECT {col} AS {col}, COUNT(*) AS count "
                        f"FROM {base_src} GROUP BY {col} ORDER BY {col}"
                    ).pl()
                    self.columns[col]["default_filter_type"] = "range"
                    if not is_timestamp and max_value != min_value:
                        lo, hi = min_value, max_value
                        self.columns[col]["normalize_mapping"] = (
                            lambda x, lo=lo, hi=hi: (x - lo) / (hi - lo) if hi != lo else 0.0
                        )
                        ps = [i / 20 for i in range(21)]
                        self.columns[col]["quantiles"] = self.con.sql(
                            f"SELECT quantile_cont({col}, {ps}) FROM {base_src} WHERE {not_null}"
                        ).fetchone()[0]
                    continue

                mins = [self.con.sql(f"SELECT MIN({col}) AS {col} FROM {base_src} WHERE {not_null}").pl()[col].item(0)]
                maxs = [self.con.sql(f"SELECT MAX({col}) AS {col} FROM {base_src} WHERE {not_null}").pl()[col].item(0)]
                if tile_src is not None:
                    mins.append(self.con.sql(f"SELECT MIN({col}) AS {col} FROM {tile_src} WHERE {not_null}").pl()[col].item(0))
                    maxs.append(self.con.sql(f"SELECT MAX({col}) AS {col} FROM {tile_src} WHERE {not_null}").pl()[col].item(0))

                min_value = min([v for v in mins if v is not None], default=None)
                max_value = max([v for v in maxs if v is not None], default=None)
                self.columns[col]["min"] = min_value
                self.columns[col]["max"] = max_value

                bin_size = 100
                if max_value is not None and min_value is not None and max_value != min_value:
                    if is_timestamp:
                        self.columns[col]["histogram"] = self.con.sql(f"""--sql
                            WITH bounds AS (
                                SELECT epoch(MIN({col})) AS mn, epoch(MAX({col})) AS mx
                                FROM {base_src} WHERE {col} IS NOT NULL
                            ),
                            with_bins AS (
                                SELECT
                                    FLOOR({bin_size} * (epoch({col}) - mn) / (mx - mn)) AS bin,
                                    CAST(to_timestamp(((FLOOR({bin_size} * (epoch({col}) - mn) / (mx - mn)) / {bin_size}) * (mx - mn)) + mn) AS TIMESTAMP) AS {col}
                                FROM {base_src}, bounds WHERE {col} IS NOT NULL
                            )
                            SELECT FIRST({col}) AS {col}, COUNT(*) AS count FROM with_bins GROUP BY bin ORDER BY {col}
                        """).pl()
                        self.columns[col]["default_filter_type"] = "range"
                    else:
                        dist = max_value - min_value
                        if dist > 0.00000001:
                            if col == "n_geoms_aggregated":
                                self.columns[col]["histogram"] = pl.from_dict(
                                    {col: [i + min_value for i in range(dist)], "count": [1 for i in range(dist)]}
                                )
                            else:
                                self.columns[col]["histogram"] = self.con.sql(f"""--sql
                                    WITH with_bins AS (
                                        SELECT
                                            FLOOR({bin_size} * ({col} - {min_value}) / ({dist})) AS bin,
                                            ((FLOOR({bin_size} * ({col} - {min_value}) / ({dist})) / {bin_size}) * {dist}) + {min_value} AS {col}
                                        FROM {base_src}
                                    )
                                    SELECT FIRST({col}) AS {col}, COUNT(*) AS count FROM with_bins GROUP BY bin ORDER BY {col}
                                    """).pl()
                            self.columns[col]["normalize_mapping"] = (
                                lambda x, lo=min_value, hi=max_value: (x - lo) / (hi - lo) if hi != lo else 0.0
                            )
                            self.columns[col]["default_filter_type"] = "range"

                            # Quantiles for non-linear ("quantile classification") colour
                            # stops - so a skewed column (e.g. population) spreads colour
                            # across the data instead of collapsing to one hue. Measure
                            # n_geoms_aggregated on the most-aggregated tile (it is 1 for
                            # every base row, so its spread only exists in the tiles).
                            if not is_timestamp:
                                qsrc = (tile_src
                                        if col == "n_geoms_aggregated" and tile_src is not None
                                        else base_src)
                                ps = [i / 20 for i in range(21)]
                                self.columns[col]["quantiles"] = self.con.sql(
                                    f"SELECT quantile_cont({col}, {ps}) FROM {qsrc} WHERE {not_null}"
                                ).fetchone()[0]

        distinct_vals_df = self.con.execute(
            f"SELECT geom_type, COUNT(*) AS cnt FROM {base_src} GROUP BY geom_type"
        ).pl()
        distinct_vals_df = distinct_vals_df.with_columns(
            pl.col("geom_type").str.strip_prefix("MULTI").alias("geom_type")
        )
        distinct_vals_df = distinct_vals_df.group_by("geom_type").agg(pl.col("cnt").sum())
        distinct_vals_df = distinct_vals_df.sort("cnt", descending=True)
        self.geometry_types = dict(zip(distinct_vals_df["geom_type"].to_list(), distinct_vals_df["cnt"].to_list()))
        LOGGER.debug("scanned columns: %s", self.columns)

    # ---- storage: parquet export / drop ------------------------------------------

    def _discover_zoom_levels(self) -> list[int]:
        rows = self.con.sql(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'zooms'"
        ).fetchall()
        prefix = self.name + "_"
        return sorted(int(t[len(prefix):]) for (t,) in rows
                      if t.startswith(prefix) and t[len(prefix):].isdigit())

    # ---- geometry encoding hooks (GeoParquetSource overrides these for WKB storage) ----
    # This source stores geometry as GeoJSON text alongside numeric bbox/centroid columns,
    # so the render path needs no geometry parse. Subclasses vary only how geometry is
    # persisted and read back.

    def _stored_geom_expr(self) -> str:
        return "ST_AsGeoJSON(geom) AS geometry"

    def _read_projection(self) -> str:
        return "* EXCLUDE (xmin, xmax, ymin, ymax)"

    def _geom_read_expr(self) -> str:
        return "ST_GeomFromGeoJSON(geometry)"

    def _selection_projection(self) -> str:
        return ("* EXCLUDE (geometry, xmin, xmax, ymin, ymax, centroid_lng, centroid_lat), "
                "ST_GeomFromGeoJSON(geometry) AS geom, ST_Point(centroid_lng, centroid_lat) AS centroid")

    def _write_parquet(self, table: str, path: str):
        # ORDER BY location so parquet row-group min/max on the bbox columns are tight,
        # which is what lets viewport queries skip row groups instead of full-scanning.
        # Partition columns are hive metadata (they live in the directory names), so they
        # are excluded from the file contents - the read restores them from the paths.
        exclude = ", ".join('"' + c + '"' for c in
                            ["geom", "centroid", *self._partition_columns])
        self.con.execute(f"""
            COPY (
                SELECT
                    * EXCLUDE ({exclude}),
                    {self._stored_geom_expr()},
                    ST_XMin(geom) AS xmin, ST_XMax(geom) AS xmax,
                    ST_YMin(geom) AS ymin, ST_YMax(geom) AS ymax,
                    ST_X(centroid) AS centroid_lng, ST_Y(centroid) AS centroid_lat
                FROM {table}
                WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
                ORDER BY ST_Y(centroid), ST_X(centroid)
            ) TO '{path}' (FORMAT PARQUET);
        """)

    def _export_parquet(self):
        os.makedirs(self._src_dir, exist_ok=True)
        self._zoom_levels = self._discover_zoom_levels()
        LOGGER.info("%s: writing %d parquet file(s) to %s", self.name,
                    len(self._zoom_levels) + 1, self._src_dir)

        t = time.perf_counter()
        full_path = os.path.join(self._src_dir, "full.parquet")
        self._write_parquet(self.name, full_path)
        self._parquet_files["full"] = full_path
        self._log_parquet_write("full.parquet", full_path, t)

        for zoom in self._zoom_levels:
            path = os.path.join(self._src_dir, f"z{zoom}.parquet")
            t = time.perf_counter()
            self._write_parquet(f"zooms.{self.name}_{zoom}", path)
            self._parquet_files[zoom] = path
            self._log_parquet_write(f"z{zoom}.parquet", path, t)

    def _log_parquet_write(self, fname: str, path: str, t: float):
        try:
            size_mb = os.path.getsize(path) / 1e6
        except OSError:
            size_mb = 0.0
        LOGGER.info("%s:   wrote %s %.3fs (%.1f MB)",
                    self.name, fname, time.perf_counter() - t, size_mb)

    def _drop_tables(self):
        self.con.execute(f"DROP TABLE IF EXISTS {self.name}")
        for zoom in self._zoom_levels:
            self.con.execute(f"DROP TABLE IF EXISTS zooms.{self.name}_{zoom}")

    def _parquet_for_zoom(self, zoom: int | float) -> str:
        if self._is_full_res(zoom):
            return self._parquet_files["full"]
        target = max((int(zoom) // ZOOM_SIMPLIFICATION_STEP) * ZOOM_SIMPLIFICATION_STEP, self.min_zoom_simplified)
        available = [z for z in self._zoom_levels if z <= target] or self._zoom_levels
        return self._parquet_files[max(available)]

    def _is_full_res(self, zoom: int | float) -> bool:
        """True when this zoom renders the full-resolution parquet (no simplified table)."""
        return self.max_zoom_simplified == 0 or zoom > self.max_zoom_simplified or not self._zoom_levels

    def _viewport_numbers(self, bounds_wkt: str):
        """The viewport envelope as plain (x0, x1, y0, y1), kept numeric so the parquet scan
        stays numeric and row-group pruning can kick in."""
        return self.con.sql(
            f"SELECT ST_XMin(g), ST_XMax(g), ST_YMin(g), ST_YMax(g) "
            f"FROM (SELECT ST_GeomFromText('{bounds_wkt}') AS g)"
        ).fetchone()

    # ---- render / read -----------------------------------------------------------

    def table_to_fetch(self, zoom: int | float) -> str:
        """A SQL sub-relation with real geom / centroid rebuilt from the stored text, for the
        drawn-polygon selection path (which needs actual geometry). The re-parse only happens
        for selections, not for every render."""
        path = self._parquet_for_zoom(zoom)
        return f"(SELECT {self._selection_projection()} FROM {self._read_sql(path)})"

    def _matched_zoom_level(self, zoom: int | float) -> int:
        """The tile zoom level _parquet_for_zoom would pick for `zoom` (the finest tile
        appropriate to the map zoom); -1 when there are no simplified tiles, or one past
        the finest level when the zoom renders full-resolution data."""
        if not self._zoom_levels:
            return -1
        if self._is_full_res(zoom):
            return max(self._zoom_levels) + 1
        target = max((int(zoom) // ZOOM_SIMPLIFICATION_STEP) * ZOOM_SIMPLIFICATION_STEP, self.min_zoom_simplified)
        available = [z for z in self._zoom_levels if z <= target] or self._zoom_levels
        return max(available)

    def matched_zoom_level(self, zoom: int | float) -> int:
        """Public view of _matched_zoom_level: which render file (tile level) a render at
        `zoom` uses. The view-update cache compares two zooms with this to decide whether
        a zoom change actually changes the data fetched."""
        return self._matched_zoom_level(zoom)

    def _budgeted_source(self, zoom, bbox: str, tile_filter: str, raw_filter: str):
        """
        Choose the render source (a parquet path) whose viewport feature count is within
        RENDER_FEATURE_BUDGET, from finest to coarsest starting at the zoom-matched
        resolution. Returns (path, is_raw). This is what actually bounds per-viewport cost:
        the zoom-matched tile is usually already under budget (one count), but a dense
        viewport steps to progressively coarser tiles rather than rendering raw.
        """
        # candidates finest -> coarsest: raw first only when the zoom is past simplification
        candidates: list[tuple[str, bool]] = []
        if self._is_full_res(zoom):
            candidates.append((self._parquet_files["full"], True))
        matched = self._matched_zoom_level(zoom)
        for z in sorted(self._zoom_levels, reverse=True):
            if matched < 0 or z <= matched:
                candidates.append((self._parquet_files[z], False))
        if not candidates:  # no simplified tiles at all
            candidates = [(self._parquet_files["full"], True)]

        for path, is_raw in candidates:
            flt = raw_filter if is_raw else tile_filter
            n = self.con.sql(
                f"SELECT COUNT(*) FROM {self._read_sql(path)} WHERE {bbox} {flt}"
            ).fetchone()[0]
            if n <= self.RENDER_FEATURE_BUDGET:
                return path, is_raw
        return candidates[-1]  # coarsest available (best effort if even it is over budget)

    def _reaggregate_parts(self, weight_sql: str):
        """
        SELECT fragments to collapse the stored (bin x dimension x family) tile rows to one
        row per (bin x family) at render time, plus the weighted-count expression `nw`.
        Dimensions/passthrough collapse to a representative value; measures re-sum; the count
        conserves. When weight_sql != '1.0' the per-bucket time weight scales the counts /
        measure sums (making n_geoms_aggregated fractional) for a sub-bucket time selection.
        """
        weighted = bool(weight_sql) and weight_sql != "1.0"
        nw = f"(n_geoms_aggregated * ({weight_sql}))" if weighted else "n_geoms_aggregated"

        parts = [f"arg_max({d}, n_geoms_aggregated) AS {d}" for d in self._dimensions]
        parts += [f"arg_max({p}, n_geoms_aggregated) AS {p}" for p in self._passthrough]
        for m in self._measures:
            parts.append(f"SUM({m}_sum * ({weight_sql})) AS {m}_sum" if weighted else f"SUM({m}_sum) AS {m}_sum")
            parts.append(f"SUM({m}_sum * ({weight_sql})) / NULLIF(SUM({nw}), 0) AS {m}"
                         if weighted else f"SUM({m}_sum) / NULLIF(SUM(n_geoms_aggregated), 0) AS {m}")
        parts.append(f"SUM({nw}) AS n_geoms_aggregated" if weighted
                     else "CAST(SUM(n_geoms_aggregated) AS BIGINT) AS n_geoms_aggregated")
        return parts, nw

    # ---- bbox predicates -----------------------------------------------------------

    def bbox_sql(self, bounds_wkt: str) -> str:
        """A numeric bbox predicate over the stored xmin/xmax/ymin/ymax columns, from a WKT."""
        x0, x1, y0, y1 = self._viewport_numbers(bounds_wkt)
        return self.bbox_sql_from_numbers(x0, y0, x1, y1)

    @staticmethod
    def bbox_sql_from_numbers(west, south, east, north) -> str:
        return f"xmax >= {west} AND xmin <= {east} AND ymax >= {south} AND ymin <= {north}"

    # ---- render plan / relation build (split so a chosen file can be re-read at a
    # different bbox - e.g. the exact-viewport bounds selection - without re-counting) ----

    def plan_render(self, zoom: int | float, bbox: str, filter_sql_string: str = "",
                    full_res_filter_sql: str = None) -> tuple[str, bool]:
        """
        Choose which parquet file a render at this zoom/viewport should read: the
        full-resolution selective-filter fallback first, then the feature-budget walk from
        the zoom-matched tile down to coarser tiles. Returns (path, is_raw); no relation is
        built here - pair with build_relation().
        """
        if full_res_filter_sql is None:
            full_res_filter_sql = filter_sql_string

        full_path = self._parquet_files["full"]
        if full_res_filter_sql.strip():
            n = self.con.sql(
                f"SELECT COUNT(*) FROM {self._read_sql(full_path)} WHERE {bbox} {full_res_filter_sql}"
            ).fetchone()[0]
            if 0 < n <= self.FULL_RES_FALLBACK_MAX_ROWS:
                LOGGER.debug("plan_render: selective filter (%s rows) -> full-res fallback", n)
                return full_path, True

        # pick the finest source whose viewport count is within the feature budget, so a
        # dense viewport steps to a coarser tile instead of dumping raw at the browser
        return self._budgeted_source(zoom, bbox, filter_sql_string, full_res_filter_sql)

    def build_relation(self, path: str, is_raw: bool, bbox: str, filter_sql_string: str = "",
                       weight_sql: str = "1.0", full_res_filter_sql: str = None) -> DuckDBPyRelation:
        """
        Build the render relation for a pre-chosen (path, is_raw) (from plan_render), as a
        lazy relation of GeoJSON-text features plus centroid coords. No count scans, so
        callers can rebuild for a different bbox cheaply.

        is_raw streams the stored rows directly (full-resolution data, or the
        selective-filter fallback); otherwise the (aggregated) tile is re-aggregated per
        (bin x geometry family): a count-weighted POINT for points, a union of the (already
        simplified) line/polygon geometries otherwise. `filter_sql_string` is applied to the
        aggregated tile and may be storage-specific (e.g. a bucketed-timestamp range widened
        to whole buckets - see render_filter_condition); `full_res_filter_sql` is the RAW
        condition for the raw path, defaulting to `filter_sql_string`.
        """
        if full_res_filter_sql is None:
            full_res_filter_sql = filter_sql_string

        if is_raw:
            return self.con.sql(f"""
                SELECT {self._read_projection()}
                FROM {self._read_sql(path)}
                WHERE {bbox} {full_res_filter_sql}
            """)

        # aggregated tile: re-aggregate per (bin x family), geometry chosen by family
        LOGGER.debug("build_relation (re-aggregate) from %s", os.path.basename(path))
        parts, nw = self._reaggregate_parts(weight_sql)
        return self.con.sql(f"""
            WITH agg AS (
                SELECT
                    geom_family,
                    {", ".join(parts)},
                    CASE geom_family
                        WHEN 'POINT' THEN ST_Point(
                            SUM(centroid_lng * {nw}) / NULLIF(SUM({nw}), 0),
                            SUM(centroid_lat * {nw}) / NULLIF(SUM({nw}), 0))
                        ELSE ST_Union_Agg({self._geom_read_expr()})
                    END AS geom
                FROM {self._read_sql(path)}
                WHERE {bbox} {filter_sql_string}
                GROUP BY lon_bin, lat_bin, geom_family
            )
            SELECT
                * EXCLUDE geom,
                ST_AsGeoJSON(geom) AS geometry,
                CASE WHEN geom_family = 'POINT' THEN 0.0 ELSE ST_Area_Spheroid(geom) END AS area,
                CAST(ST_GeometryType(geom) AS VARCHAR) AS geom_type,
                ST_X(ST_Centroid(geom)) AS centroid_lng,
                ST_Y(ST_Centroid(geom)) AS centroid_lat
            FROM agg
            WHERE geom IS NOT NULL AND NOT ST_IsEmpty(geom)
        """)

    def get_data(self, zoom: int | float, bounds_wkt: str, filter_sql_string: str = "",
                 weight_sql: str = "1.0", full_res_filter_sql: str = None) -> DuckDBPyRelation:
        """
        A lazy relation of the features to render at this zoom/viewport, as GeoJSON text plus
        centroid coords. Three cases:

        1. Full-resolution zoom (or a selective filter) -> stream the ACTUAL features from the
           full-resolution parquet, bbox-pruned. The selective-filter case is the
           filter-ANY-column guarantee: when a filter matches few features in view, the real
           matching rows are rendered (exact for any column, incl. non-dimension ids), so a
           narrow filter still shows real data even zoomed out.
        2. Aggregated zoom -> re-aggregate the tile per (bin x geometry family): a
           count-weighted POINT for points, a union of the (already simplified) line/polygon
           geometries otherwise. The filter is applied first, so filtering a dimension is
           exact; a measure/passthrough filter is approximate on the aggregated tile (but the
           selective case in (1) catches the narrow filters where that would matter).

        `filter_sql_string` is applied to the aggregated tile and may be storage-specific
        (e.g. a bucketed-timestamp range widened to whole buckets - see
        render_filter_condition). `full_res_filter_sql` is the RAW condition applied to the
        full-resolution parquet (case 1); it defaults to `filter_sql_string` for callers that
        pass a raw condition, but Map passes the un-widened form so the fallback is exact.
        """
        bbox = self.bbox_sql(bounds_wkt)
        path, is_raw = self.plan_render(zoom, bbox, filter_sql_string, full_res_filter_sql)
        return self.build_relation(path, is_raw, bbox, filter_sql_string, weight_sql, full_res_filter_sql)

    def path_for_zoom(self, zoom: int | float) -> tuple[str, bool]:
        """(path, is_raw) the zoom-matched render would use, without a feature-budget walk."""
        is_raw = self._is_full_res(zoom)
        return self._parquet_for_zoom(zoom), is_raw

    def renders_coarsest_tile(self, zoom: int | float) -> bool:
        """
        True when a render at `zoom` reads the coarsest (most aggregated) tile - whose
        features cover the whole world, so the map can hold that whole-world dataset on the
        layer once instead of re-fetching per viewport. False for full-resolution zooms and
        for sources with no aggregated tiles (there, the 'whole world' is the full dataset).
        """
        if not self._zoom_levels or self._is_full_res(zoom):
            return False
        return self._matched_zoom_level(zoom) == min(self._zoom_levels)

    def describe_zoom_regime(self, zoom: int | float) -> str:
        """A human-readable description of what a render at `zoom` would read (for
        debug_summary)."""
        if not self._zoom_levels:
            return "full-res parquet (no aggregated tiles)"
        if self._is_full_res(zoom):
            return f"full-res parquet (past simplified levels, max z{max(self._zoom_levels)})"
        level = self._matched_zoom_level(zoom)
        if level == min(self._zoom_levels):
            return f"coarsest tile z{level} (whole world)"
        return f"aggregated tile z{level}"

    def set_geojson_data(self, data: DuckDBPyRelation):
        """Assemble GeoJSON FeatureCollections (features + centroids) from a relation carrying
        `geometry` text and centroid_lng/lat."""
        self.set_geojson_frame(data.pl())

    def set_geojson_frame(self, frame: pl.DataFrame):
        """Assemble GeoJSON FeatureCollections (features + centroids) from an already
        materialized frame (see set_geojson_data) - avoids a second materialization."""
        features, centroids = [], []
        for row in frame.iter_rows(named=True):
            props = {k: _json_safe(v) for k, v in row.items()
                     if k not in ("geometry", "centroid_lng", "centroid_lat")}
            features.append({"type": "Feature", "geometry": json.loads(row["geometry"]), "properties": props})
            centroids.append({
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [row["centroid_lng"], row["centroid_lat"]]},
                "properties": props,
            })
        self.data_geojson = {"type": "FeatureCollection", "features": features}
        self.data_centroid_geojson = {"type": "FeatureCollection", "features": centroids}

    def _setup_render(self):
        initial_data = self.get_data(0, GLOBAL_MAP_BOUNDS_WKT)
        frame = initial_data.pl()
        self.set_geojson_frame(frame)
        # snapshot the initial (whole-world) dataset for cheap re-pushes when the map
        # returns to whole-world view (Map.push_world_cache): the coarsest-tile data is
        # zoom-independent, so it stays valid until the source's filters change.
        self.world_geojson = self.data_geojson
        self.world_centroid_geojson = self.data_centroid_geojson
        self.world_schema = frame.schema
        self.maplibre_source = GeoJSONSource(data=self.data_geojson)
        self.maplibre_centroid_source = GeoJSONSource(data=self.data_centroid_geojson)

    # ---- filtering hooks (used by Map to build per-zoom filter SQL) ---------------

    def render_filter_condition(self, filter, zoom) -> str:
        """
        On the aggregated tiles a bucketed-timestamp dimension is stored TRUNCATED to its
        granularity, so a raw range must be widened to whole buckets (otherwise a selection
        inside one bucket excludes that bucket's truncated value and nothing shows). The
        full-resolution table keeps the exact raw condition.
        """
        if (
            getattr(filter, "filter_type", None) == "range"
            and getattr(filter, "is_timestamp", False)
            and filter.column in self._time_bucket
            and not self._is_full_res(zoom)
        ):
            gran = self._time_bucket[filter.column]
            col = filter.column
            lo = filter._sql_literal(filter.range_lower)
            hi = filter._sql_literal(filter.range_upper)
            return f"({col} BETWEEN date_trunc('{gran}', {lo}) AND date_trunc('{gran}', {hi}))"
        return filter.to_sql_condition()

    def render_time_weight(self, filter, zoom) -> str:
        """
        Per-row weight in [0, 1] scaling a bucket's aggregated count for a sub-bucket time
        selection = overlap([ts, ts+gran), [lo, hi]) / bucket-length. Assumes data is spread
        evenly within a bucket (exact for uniform data, an estimate otherwise). "1.0" when it
        doesn't apply (non-time filter, or full-resolution where the raw range is exact).
        """
        if (
            getattr(filter, "filter_type", None) == "range"
            and getattr(filter, "is_timestamp", False)
            and filter.column in self._time_bucket
            and not self._is_full_res(zoom)
        ):
            gran = self._time_bucket[filter.column]
            col = filter.column
            lo = filter._sql_literal(filter.range_lower)
            hi = filter._sql_literal(filter.range_upper)
            nxt = f"({col} + INTERVAL '1 {gran}')"
            return (
                f"(greatest(0.0, epoch(least({nxt}, {hi})) - epoch(greatest({col}, {lo}))) "
                f"/ nullif(epoch({nxt}) - epoch({col}), 0))"
            )
        return "1.0"
