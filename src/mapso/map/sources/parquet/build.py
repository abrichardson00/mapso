"""The build pipeline: input relation -> base table -> zoom plan -> column classification
-> per-zoom cascade -> parquet export, or partitioned, or attached to remote tiles."""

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
    """The build steps of ParquetSource; uses the other parquet mixins."""

    DENSE_BIN_TARGET = 8  # a densest bin above this deepens the max zoom (up to the cap)
    MAX_ZOOM_CAP = 16

    _persist_full_res = True  # False for a source that streams full resolution remotely

    # ---- orchestration ----------------------------------------------------------------

    def _timed(self, steps: list, label: str, fn: Callable[[], None]):
        t = time.perf_counter()
        fn()
        dt = time.perf_counter() - t
        steps.append((label, dt))
        LOGGER.info("%s: %-28s %8.3fs", self.name, label, dt)

    def _run_build(self, data: DataInput, geometry: GeometrySpec, rebuild: bool):
        """Build the source, or load a matching cached build."""
        t_start = time.perf_counter()
        steps: list[tuple[str, float]] = []
        timed = lambda label, fn: self._timed(steps, label, fn)  # noqa: E731
        self._geometry = geometry

        # taken for a throwaway build too, so refresh() can tell whether the input changed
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
            timed("attach remote tiles", self._attach_remote)
        elif self._partition_columns:
            # so the build peaks at one partition, not the whole dataset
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
        Pick the VARCHAR columns to cast to TIMESTAMP: those in parse_dates, and those whose
        every non-null value is an ISO-8601 date/time (dd/mm/yyyy is never guessed).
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
        """The SELECT list for a base-table row: geometry as ``geom``, dates cast."""
        geometry = self._geometry
        consumed = list(geometry.consumed)
        replaces = [f"{expr} AS {_q(col)}" for col, expr in self._date_casts.items()]
        if consumed == ["geom"]:
            # replace in place to keep the column order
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
        """Create the `{name}` base table in one pass; partitions pass a WHERE and no index."""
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
        # the pyramid floor, unless the pyramid is shallower than it
        if layout.max_zoom_simplified >= MIN_ZOOM_SIMPLIFIED:
            layout.min_zoom_simplified = max(layout.min_zoom_simplified, MIN_ZOOM_SIMPLIFIED)

    def _deepen_for_clustering(self):
        """
        Deepen the max zoom while the densest bin is still crowded.

        The policy plans from average density, too shallow for clustered data: a dense
        city past the max zoom would render raw.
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
        """Run the per-zoom cascade on the backend, over the finalised zoom range."""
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
        """Build each partition in turn, with the global plan, into its own hive directory."""
        # stale {col}={value} dirs from an earlier partitioning would match the globs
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
                # the same zoom levels for every partition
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
        """The zoom levels build_zoom_tables would produce from the finalised plan."""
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
        """Point the layout at the remote tiles (parquet_url) instead of building them."""
        layout = self.layout
        layout.zoom_levels = self._remote_zoom_levels()
        layout.parquet_files = self._tile_files(layout.zoom_levels)
        LOGGER.info("%s: reading %d parquet file(s) from %s", self.name,
                    len(layout.zoom_levels) + 1, self._parquet_url)
        self._drop_tables()
