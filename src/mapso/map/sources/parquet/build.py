"""
The build pipeline: input relation -> base table (geometry decoded, dates normalised,
derived columns) -> stats scan (zoom plan) -> column classification -> per-zoom cascade ->
parquet export -> drop the in-memory tables. Or, per option: the same cascade one
partition at a time into hive directories, or no cascade at all and an attach to tiles
that already exist at a remote URL.

Everything reads the input through ``DataInput.from_sql`` - one FROM fragment - so a
frame, a file and a query are built by identical SQL. The base table's projection does
the geometry decode, the ISO date casts and the derived columns in ONE pass (the old
per-column ``ALTER TABLE`` is gone).
"""

from __future__ import annotations

import os
import shutil
import time
from collections.abc import Callable

from mapso.config import RESERVED_COLUMNS, ZOOM_SIMPLIFICATION_STEP
from mapso.logs import LOGGER
from mapso.map.config import MIN_ZOOM_SIMPLIFIED
from mapso.map.inputs.base import DataInput
from mapso.map.inputs.geometry import GeometrySpec
from mapso.map.partitions import partition_where, validate_partitions
from mapso.simplification import ZoomPlan, deepen_max_zoom
from mapso.simplification.base import FAMILIES


def _q(col: str) -> str:
    return '"' + col.replace('"', '""') + '"'


class BuildMixin:
    """Expects on ``self``: ``name``, ``con``, ``layout``, ``_policy``, ``_backend``,
    ``_parse_dates``, ``_partition_columns``, ``_partition_specs``, ``_parquet_url``,
    ``_src_dir``, ``_dimension_max_cardinality`` plus the Storage/Cache/Classify/Stats/
    Render mixins."""

    # Clustering deepening (see _deepen_for_clustering): if the densest bin at the policy's
    # max zoom holds more than this, push the max zoom deeper, up to the cap.
    DENSE_BIN_TARGET = 8
    MAX_ZOOM_CAP = 16

    # whether the full-resolution rows are spilled to local parquet. A source that streams
    # full resolution from a remote catalogue sets this False: it keeps only the zoom
    # pyramid locally and leaves parquet_files['full'] pointing at the remote read.
    _persist_full_res = True

    # ---- orchestration ----------------------------------------------------------------

    def _timed(self, steps: list, label: str, fn: Callable[[], None]):
        t = time.perf_counter()
        fn()
        dt = time.perf_counter() - t
        steps.append((label, dt))
        LOGGER.info("%s: %-28s %8.3fs", self.name, label, dt)

    def _run_build(self, data: DataInput, geometry: GeometrySpec, rebuild: bool):
        """The whole constructor-time pipeline (see module docstring)."""
        t_start = time.perf_counter()
        steps: list[tuple[str, float]] = []
        timed = lambda label, fn: self._timed(steps, label, fn)  # noqa: E731
        self._geometry = geometry

        # A cached build is reused only when the DATA and the pipeline settings both still
        # match (see _load_cached_build); otherwise everything below runs as normal.
        # Taken for a throwaway build too (cheap next to the build: row hashes for small
        # inputs, file stats / a count for big ones), so Map.refresh() can tell whether
        # the input changed even when nothing is persisted (is_stale).
        fingerprint = None if self._parquet_url is not None else self._data_fingerprint(data)
        self._built_fingerprint = fingerprint
        if (self._cache_is_usable() and fingerprint is not None and not rebuild
                and self._load_cached_build(fingerprint)):
            steps.append(("reuse cached build", 0.0))
            timed("column scan (stats)", self.scan_columns)
            timed("initial render", self._setup_render)
            data.release(self.con)
            LOGGER.info("%s: ready from cache in %.3fs", self.name, time.perf_counter() - t_start)
            return

        from_sql = data.from_sql(self.con)
        if self._partition_columns:
            # validates columns/nulls/cardinality/path-safe values; returns the existing
            # (col -> value) combinations, one per partition directory
            self._partition_specs = validate_partitions(
                from_sql, self._partition_columns, self._dimension_max_cardinality,
                RESERVED_COLUMNS, con=self.con,
            )

        self._cleanup_existing_tables()
        timed("plan date casts", lambda: self._plan_date_casts(from_sql, data.schema(self.con)))
        timed("base table (geom, index)", lambda: self._create_base_table(from_sql))
        timed("scan data (zoom plan)", self._scan_data)
        timed("classify columns", self._classify_columns)
        if self._parquet_url is not None:
            # remote attach: the tiles already exist at the URL, so no cascade and no
            # local export - just point the layout at the remote files (and drop the
            # in-memory tables: everything downstream reads from the remote parquet)
            timed("attach remote tiles", self._attach_remote)
        elif self._partition_columns:
            # the global table has done its job (zoom plan + classification); drop it so
            # the per-partition builds peak at one partition + its cascade, not the whole
            # dataset + its cascade
            timed("drop global base table", self._drop_tables)
            timed("partitioned build", lambda: self._build_partitions(from_sql))
        else:
            timed("simplified tables (cascade)", self._generate_simplified_tables)
            timed("export parquet", self._export_parquet)
        if fingerprint is not None and self._cache_is_usable():
            # written last: the partitioned build rmtree's _src_dir before writing
            self._write_manifest(fingerprint)
        timed("column scan (stats)", self.scan_columns)
        timed("drop in-memory tables", self._drop_tables)
        timed("initial render", self._setup_render)
        data.release(self.con)
        LOGGER.info(
            "%s: build total %.3fs | slowest: %s",
            self.name, time.perf_counter() - t_start,
            "  ".join(f"{label}={dt:.3f}s" for label, dt in sorted(steps, key=lambda s: -s[1])[:3]),
        )

    # ---- base table -------------------------------------------------------------------

    def _cleanup_existing_tables(self):
        self.con.execute(f"DROP TABLE IF EXISTS {self.name};")
        existing = self.con.sql("""
            SELECT table_name FROM information_schema.tables WHERE table_schema = 'zooms'
        """).fetchall()
        for (table_name,) in existing:
            suffix = table_name[len(self.name) + 1:]
            if table_name.startswith(self.name + "_") and suffix.isdigit():
                self.con.execute(f"DROP TABLE IF EXISTS zooms.{table_name};")

    def _plan_date_casts(self, from_sql: str, schema: list[tuple[str, str]]):
        """
        Decide, ONCE over the whole input, which VARCHAR columns become TIMESTAMP in the
        base table: those named in parse_dates (with their strptime format), and those
        whose every non-null value is an unambiguous ISO-8601 date/time string. Ambiguous
        formats (dd/mm/yyyy) are never auto-converted. One aggregate query probes every
        candidate column in a single scan.
        """
        casts: dict[str, str] = {}
        for col, fmt in self._parse_dates.items():
            casts[col] = f"strptime({_q(col)}, '{fmt}')"
        candidates = [c for c, t in schema
                      if t == "VARCHAR" and c not in casts and c not in self._geometry.consumed]
        if candidates:
            exprs = []
            for c in candidates:
                q = _q(c)
                exprs.append(f"COUNT(*) FILTER (WHERE {q} IS NOT NULL)")
                exprs.append(f"COUNT(*) FILTER (WHERE strpos({q}, '-') > 0 AND length({q}) >= 8 "
                             f"AND try_cast({q} AS TIMESTAMP) IS NOT NULL)")
            counts = self.con.sql(f"SELECT {', '.join(exprs)} FROM {from_sql}").fetchone()
            for i, c in enumerate(candidates):
                non_null, iso = counts[2 * i], counts[2 * i + 1]
                if non_null and iso == non_null:
                    casts[c] = f"try_cast({_q(c)} AS TIMESTAMP)"
                    LOGGER.debug("%s: casting ISO date-string column %s to TIMESTAMP", self.name, c)
        self._date_casts = casts

    def _base_projection(self) -> str:
        """The SELECT list turning an input row into a base-table row: geometry decoded to
        ``geom`` (its source column(s) consumed), date strings cast, everything else kept
        in place."""
        geometry = self._geometry
        consumed = list(geometry.consumed)
        replaces = [f"{expr} AS {_q(col)}" for col, expr in self._date_casts.items()]
        if consumed == ["geom"]:
            # the geometry column already has the right name: replace it in place so the
            # column order is untouched
            replaces.append(f"{geometry.expr} AS geom")
            consumed = []
            append_geom = ""
        else:
            append_geom = f", {geometry.expr} AS geom"
        star = "*"
        if consumed:
            star += " EXCLUDE (" + ", ".join(_q(c) for c in consumed) + ")"
        if replaces:
            star += " REPLACE (" + ", ".join(replaces) + ")"
        return star + append_geom

    def _create_base_table(self, from_sql: str, where: str = "", index: bool = True):
        """Create the `{name}` base table from the input relation: geometry decoded, dates
        normalised, derived columns added - one pass. The per-partition builds reuse this
        with a WHERE on the partition columns (no RTREE index - nothing queries it
        spatially before the parquet export)."""
        t = time.perf_counter()
        self.con.execute(f"""
            CREATE TABLE {self.name} AS (
                WITH geom_table AS (
                    SELECT {self._base_projection()} FROM {from_sql} {where}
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
        if index:
            t = time.perf_counter()
            self.con.execute(f"CREATE INDEX {self.name}_idx ON {self.name} USING RTREE (geom);")
            LOGGER.debug("%s: rtree index %.3fs", self.name, time.perf_counter() - t)

    # ---- zoom plan --------------------------------------------------------------------

    def _scan_data(self):
        """One-time scan feeding the simplification policy its per-zoom plan."""
        stats = self._backend.scan_stats(self.name)
        layout = self.layout
        layout.is_point_like = stats.is_point_like
        self._plan = self._policy.plan(stats)
        layout.min_zoom_simplified = self._plan.min_zoom
        layout.max_zoom_simplified = self._plan.max_zoom
        if self._plan.deepen_for_clustering:
            self._deepen_for_clustering()
        # MIN_ZOOM_SIMPLIFIED is the pyramid floor: below it a zoom would render the
        # coarsest tile anyway, so start the pre-simplified tiles there. Applied only when
        # the (deepened) pyramid reaches the floor - a shallower pyramid keeps its own
        # start, since there is no tile at the floor to start from.
        if layout.max_zoom_simplified >= MIN_ZOOM_SIMPLIFIED:
            layout.min_zoom_simplified = max(layout.min_zoom_simplified, MIN_ZOOM_SIMPLIFIED)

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
        layout = self.layout
        if layout.max_zoom_simplified >= self.MAX_ZOOM_CAP:
            return
        z = layout.max_zoom_simplified
        bin_lengths = {f: self._bin_length(z, f) for f in FAMILIES}
        t = time.perf_counter()
        max_per_bin = self._backend.densest_bin(self.name, bin_lengths)
        LOGGER.debug("%s: densest-bin scan (z%s) %.3fs", self.name, z, time.perf_counter() - t)
        new_max = deepen_max_zoom(layout.max_zoom_simplified, max_per_bin,
                                  self.DENSE_BIN_TARGET, self.MAX_ZOOM_CAP)
        if new_max != layout.max_zoom_simplified:
            LOGGER.debug("deepened max_zoom_simplified to %s (densest bin held %s)",
                         new_max, max_per_bin)
        layout.max_zoom_simplified = new_max

    def _bin_length(self, zoom: int | float, family: str = "POINT") -> float:
        return self._plan.bin_length(zoom, family)

    # ---- cascade + export -------------------------------------------------------------

    def _generate_simplified_tables(self):
        """The per-zoom cascade, executed by the compute backend (DuckDB SQL today). Runs on
        the FINALISED zoom range - after clustering deepening and the pyramid floor - with
        the policy's per-zoom bin/tolerance functions."""
        layout = self.layout
        plan = ZoomPlan(layout.min_zoom_simplified, layout.max_zoom_simplified,
                        self._plan.bin_length, self._plan.simplify_tolerance,
                        self._plan.max_features_per_bin)
        self._backend.build_zoom_tables(
            self.name, plan, layout.dimensions, layout.measures,
            layout.passthrough, layout.time_bucket,
        )

    def _discover_zoom_levels(self) -> list[int]:
        rows = self.con.sql(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'zooms'"
        ).fetchall()
        prefix = self.name + "_"
        return sorted(int(t[len(prefix):]) for (t,) in rows
                      if t.startswith(prefix) and t[len(prefix):].isdigit())

    def _export_parquet(self):
        os.makedirs(self._src_dir, exist_ok=True)
        layout = self.layout
        layout.zoom_levels = self._discover_zoom_levels()
        files = self._tile_files(layout.zoom_levels)
        LOGGER.info("%s: writing %d parquet file(s) to %s", self.name,
                    len(layout.zoom_levels) + int(self._persist_full_res), self._src_dir)
        if self._persist_full_res:
            t = time.perf_counter()
            self._write_parquet(self.name, files["full"])
            layout.parquet_files["full"] = files["full"]
            self._log_parquet_write("full.parquet", files["full"], t)
        for zoom in layout.zoom_levels:
            t = time.perf_counter()
            self._write_parquet(f"zooms.{self.name}_{zoom}", files[zoom])
            layout.parquet_files[zoom] = files[zoom]
            self._log_parquet_write(f"z{zoom}.parquet", files[zoom], t)

    def _log_parquet_write(self, fname: str, path: str, t: float):
        try:
            size_mb = os.path.getsize(path) / 1e6
        except OSError:
            size_mb = 0.0
        LOGGER.info("%s:   wrote %s %.3fs (%.1f MB)", self.name, fname, time.perf_counter() - t, size_mb)

    def _drop_tables(self):
        self.con.execute(f"DROP TABLE IF EXISTS {self.name}")
        for zoom in self.layout.zoom_levels:
            self.con.execute(f"DROP TABLE IF EXISTS zooms.{self.name}_{zoom}")

    # ---- partitioned build ------------------------------------------------------------

    def _build_partitions(self, from_sql: str):
        """
        The partitioned build: the global base table is already dropped; here each
        partition's rows are selected out of the input relation with a WHERE, run through
        the SAME cascade (global zoom range, global column classification - so every
        partition gets an identical schema and the same zoom levels), written to its own
        hive directory, and dropped before the next partition. Peak memory is one
        partition + its cascade, not the whole dataset + its cascade.
        """
        # a re-add may use different partition columns than before: stale {col}={value}
        # dirs would otherwise be swept in by the partition globs
        shutil.rmtree(self._src_dir, ignore_errors=True)
        layout = self.layout
        t_all = time.perf_counter()
        for i, spec in enumerate(self._partition_specs):
            t = time.perf_counter()
            part_dir = self._partition_dir(spec)
            os.makedirs(part_dir, exist_ok=True)

            self._create_base_table(from_sql, where=partition_where(spec), index=False)
            n_rows = self.con.sql(f"SELECT COUNT(*) FROM {self.name}").fetchone()[0]
            self._generate_simplified_tables()

            if i == 0:
                # the zoom set is identical for every partition (global plan); the read
                # globs cover all partitions at once
                layout.zoom_levels = self._discover_zoom_levels()
                layout.parquet_files = self._tile_files(layout.zoom_levels)

            self._write_parquet(self.name, os.path.join(part_dir, "full.parquet"))
            for zoom in layout.zoom_levels:
                self._write_parquet(f"zooms.{self.name}_{zoom}", os.path.join(part_dir, f"z{zoom}.parquet"))
            self._drop_tables()
            LOGGER.info("%s:   partition %s built (%s rows) in %.3fs", self.name,
                        "/".join(f"{c}={spec[c]}" for c in self._partition_columns),
                        f"{n_rows:,}", time.perf_counter() - t)
        LOGGER.info("%s: %d partition(s) built in %.3fs", self.name,
                    len(self._partition_specs), time.perf_counter() - t_all)

    # ---- remote attach ----------------------------------------------------------------

    def _remote_zoom_levels(self) -> list[int]:
        """The tile zoom levels the remote build produced, without running the cascade:
        the exact set build_zoom_tables derives from the finalised plan (see
        backends/duckdb.py) - safe because the remote tiles were built from the same data
        and options, which finalise the same plan here."""
        layout = self.layout
        if layout.max_zoom_simplified == 0:
            return []
        return [
            ZOOM_SIMPLIFICATION_STEP * i
            for i in range(
                layout.min_zoom_simplified // ZOOM_SIMPLIFICATION_STEP,
                (layout.max_zoom_simplified // ZOOM_SIMPLIFICATION_STEP) + 1,
            )
        ]

    def _attach_remote(self):
        """
        Remote attach (parquet_url): no cascade, no local export. The zoom levels come
        from the finalised plan and the layout points at the remote files (a single file
        each, or the partition glob), so every render/selection/filter read streams from
        the remote location via _read_sql. The initial render (right after this in the
        pipeline) is the first real remote read - a missing file, bad auth or a tile set
        built from different data/options fails here, at add_data time.
        """
        layout = self.layout
        layout.zoom_levels = self._remote_zoom_levels()
        layout.parquet_files = self._tile_files(layout.zoom_levels)
        LOGGER.info("%s: reading %d parquet file(s) from %s", self.name,
                    len(layout.zoom_levels) + 1, self._parquet_url)
        self._drop_tables()
