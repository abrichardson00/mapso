# AGENTS.md

## Overview

`mapso` (repo: duckdb-tile-server) is a Python map widget for rendering large geospatial
datasets in notebooks. You hand it a polars dataframe with a `geom` column (WKT); it renders
in a MapLibre map that stays fast at every zoom, and lets you query data back as dataframes
based on viewport bounds or drawn polygons.

Despite the repo name there is **no HTTP tile server yet**. Data path: polars df →
in-memory DuckDB (spatial extension) → zoom pyramid spilled to parquet on disk → GeoJSON
pushed to a MapLibre widget over the anywidget comm.

## Commands

```bash
uv sync                 # install (uv.lock is checked in; package installed editable)
uv run pytest           # test suite
uv run mkdocs serve     # docs site (mkdocs-material; sources live in docs/)
uv run marimo edit examples/08_earthquakes.py   # walkthrough notebooks
```

- Tests: pytest, `testpaths = ["tests"]`, `pythonpath = ["tests"]` so the shared
  `tests/testutil.py` helper imports from any test folder.
- Examples 01–11 are marimo notebooks over the CSVs in `test_data/`.

## Repository layout

```
src/mapso/
  map/
    map.py            Map core: sources + layers + filters + view state (mixins)
    mixins/           data (add_data/selection state), layer_api, filtering,
                      selection, interaction (view updates + render cache), widget
    sources/          source.py (base), parquet_source.py (the unified source),
                      geoparquet_source.py, dataframe_source.py,
                      dynamic_dataframe_source.py
    layers/           circle, point, fill, fill-extrusion, line, heatmap, text
    filters/          multi_select, range (server-side or client-side)
    bundle.py         serialize a map to a parquet + manifest bundle
    helpers.py        spatial_duckdb_connect, WKT/bounds conversions
  simplification/     zoom plans: policies/ (DensityPolicy default, LegacyPolicy,
                      NoSimplification) + backends/ (compute engines that execute a
                      plan: DuckDB today, e.g. Spark SQL + Sedona later)
  ui/marimo/          MarimoMap + filter_options / layer_options UI
  ui/jupyter/         JupyterMap (auto-refreshing selection output)
  synthetic.py        seeded synthetic datasets for tests/benchmarks
examples/             marimo notebooks
tests/                pytest suite
docs/                 mkdocs site
test_data/            CSVs/parquet used by examples and tests
TODO                  working backlog
```

## Architecture: how a source is built

`add_data()` (mixins/data.py) picks a backend by `storage=`:
- `"geoparquet"` (DEFAULT) → `GeoParquetSource`, a subclass of `ParquetSource` that only
  overrides the geometry-encoding hooks: geometry stored as native WKB `GEOMETRY`
  (standard GeoParquet, compact, GDAL/QGIS-interoperable).
- `"parquet"` → base `ParquetSource`: geometry stored as GeoJSON text.

`ParquetSource` (sources/parquet_source.py) is the single code path for all geometry
types. Its `__init__` runs the whole build:
1. `CREATE TABLE {name}` in the shared in-memory DuckDB: WKT `geom` → real geometry, plus
   `centroid`/`area`/`geom_type`; date strings normalized (explicit `parse_dates` or auto
   ISO detection); RTREE index on `geom`.
2. `_scan_data`: backend stats scan (10k-row sample: median points/geom, extent, total
    vertices) → `SimplificationPolicy.plan()` (default `DensityPolicy`) picks pyramid
    min/max zoom; `_deepen_for_clustering` deepens max zoom when the backend's densest-bin
    probe (on the same per-family grids) finds >8 features (capped at z16, math in
    `simplification.deepen_max_zoom`) — unless the plan opts out via
    `ZoomPlan(deepen_for_clustering=False)`, as `NoSimplification` does: its max zoom 0
    (no tiles, always full-res renders) is final, and the deepener must not override it.
3. `_classify_columns`: each column → **dimension** (≤ `dimension_max_cardinality` (50)
   distinct; timestamps truncated to the finest bucket granularity that fits the budget),
   **measure** (numeric → mean + sum), or **passthrough** (MODE). Dimensions are GROUP BY
   keys, which is what makes filtering aggregated views exact.
4. `_generate_simplified_tables` → `backend.build_zoom_tables`: per-zoom tables
    `zooms.{name}_{z}`, cascaded finest→coarsest (each level aggregates the one below).
    Group by
   (lon_bin × lat_bin × geom_family × dimensions); points → count-weighted point,
    lines/polygons → `ST_Simplify(ST_Union_Agg(...))` (keep the raw union if
    simplification collapses it — do NOT fall back to the envelope: the bbox of a
    scattered/antimeridian union becomes a giant rectangle). Binning is on PER-FAMILY
    grids: points on `TARGET_BIN_PX`, lines/polygons on `TARGET_BIN_PX_NONPOINT`
    (per-source: `DensityPolicy(target_bin_px_nonpoint=...)`; both default to 1 px —
    line-heavy datasets usually want the non-point one coarser, since a 1px bin merges
    almost nothing for features far bigger than a px). Placement is
    centroid for points, bbox-center for lines/polygons (a centroid can fall outside its
    own geometry), so `lon_bin`/`lat_bin` are family-local grid indices — never compare
   them across families. An optional per-group detail budget
   (`MAX_FEATURES_PER_BIN` / `DensityPolicy(max_features_per_bin=N)`) keeps only the N
   LARGEST members of each group (ST_Length for lines, ST_Area for polygons) in the drawn
   union; counts and measures still cover ALL members, so feature conservation and
   density encoding stay exact.
5. `scan_columns`: per-column stats (min/max, ≤500 distinct values, histograms,
    quantiles, default filter types) + geometry-type counts.
6. `_export_parquet` → `_drop_tables`: every in-memory table is dropped; renders read
    only from parquet.

**Partitioned build** (`add_data(partitions=[...])`, for large inputs): the zoom plan and
column classification are computed GLOBALLY on the full base table, then the table is
dropped and each existing (col1=v1, col2=v2, ...) combination is built ONE AT A TIME —
polars-filtered rows → same cascade (global plan) → written to its own hive directory
`{parquet_dir}/{name}/{col1}={v1}/{col2}={v2}/full.parquet, z{z}.parquet` → tables
dropped → next partition. Peak build memory is the largest partition + its cascade, not
the whole dataset. Partition columns are FORCED to be dimensions (cardinality ≤
`dimension_max_cardinality` enforced), which is the invariant that keeps tile groups from
colliding across partitions: the union of the partition files is exactly the
unpartitioned build. Partition columns are hive metadata — NOT written into the files
(`_write_parquet` excludes them); validation rejects nulls, high cardinality, and
path-unsafe values (see `mapso/map/partitions.py`). A re-add wipes `{name}/` first, so
stale `{col}={value}` dirs from a different partitioning can't leak into the globs.

The spatial-compute stages (the stats scan, densest-bin probe, and the cascade) run in a
compute backend behind the `SimplificationBackend` interface
(`simplification/backends/`): `DuckDBBackend` (backends/duckdb.py) today; the interface
is engine-agnostic so Spark SQL + Sedona (essentially the same ST_* functions) can
implement it. `ParquetSource` keeps the orchestration: policy selection, zoom-range
finalisation, column classification, parquet export.

**Rendering** (`get_data`/`plan_render`/`build_relation`): viewport queries stream from
parquet with numeric bbox row-group pruning (files are written sorted by centroid so
row-group min/max are tight). For partitioned sources the "parquet path" is a GLOB over
the partition dirs, and every read goes through `ParquetSource._read_sql` — which adds
DuckDB `hive_types` so the partition columns are restored from the `{col}={value}` dir
names with their original types (auto type-inference alone can't be trusted, e.g. floats
come back VARCHAR). A WHERE on a partition column then prunes to that partition's files
(`Scanning Files: N/M` in EXPLAIN); a filter matching exactly one file gets its COUNT
constant-folded from metadata (no scan node at all). Two caps keep it bounded:
- `RENDER_FEATURE_BUDGET = 75_000` — a dense viewport steps to progressively coarser
  tiles until the count fits.
- `FULL_RES_FALLBACK_MAX_ROWS = 20_000` — a filter matching ≤ this many in-viewport rows
  renders the ACTUAL features from `full.parquet` (exact for any column, incl. ids, at any
  zoom).

Render-cache hysteresis lives in mixins/interaction.py: world regime (coarsest tile,
whole-world dataset held once on the layer) vs dynamic regime (buffered-viewport
superset, `render_buffer_fraction=0.2`, refetch only on `zoom_hysteresis=1.0` zoom moves
or viewport escape).

**Selection**: sources added with `selected_by=["bounds", "polygon", "click"]` return
lazy DuckDB relations (`get_data_in_bounds()`, `get_data_in_polygon(s)`,
`get_data_in_selected_polygons()`, `get_clicked_data()`, ...); materialize with
`.pl()`/`.df()`. In marimo, cells calling these re-run on every map interaction.
`get_clicked_data()` (selected_by="click") resolves the LAST map click to the data row(s)
at the cursor: the maplibre `clicked` event only carries the lng/lat (the rendered feature
itself isn't exposed by the widget), so the feature is identified with a spatial pick on
the data - features within a pick radius of the click point, nearest first, honouring all
active filters. The default radius is `CLICK_TOLERANCE_PX` (10) screen pixels at the
click's zoom (a few km zoomed out, a few metres zoomed in); pass `within_meters=` to
override. Like the other selections it's lazy and has a `full_resolution` flag (default
True = underlying raw data, False = current-zoom aggregation).

## Gotchas / constraints

- **Parquet is always written to real files, never in-memory.** By default a throwaway
  `tempfile.mkdtemp(prefix="mapsrc_{name}_")` (never cleaned up — accumulates in the
  system temp dir); `add_data(persist_parquet_files=True)` instead writes to `temp/{name}/`
  (gitignored) so the tiles can be inspected. Contents: `full.parquet` + `z{zoom}.parquet`
  (or, with `partitions=`, one `{col}={value}/` dir per partition holding those files).
  `parquet_dir` remains a `ParquetSource.__init__` param only.
- **Build timing is logged** through `LOGGER` (mapso/logs.py): the whole
  `add_data` → layer → widget/display path is instrumented — info-level per-step lines
  plus a "build total / slowest" summary per `add_data`, per-zoom cascade lines (rows),
  per-parquet-file lines (MB), and `map: add_source/add_layer/show()/_mime_` widget-push
  lines (feature counts); debug-level per-query detail (scans, index, date normalisation).
  Enable with `configure_logging("INFO")` (or `"DEBUG")` in the notebook/app; the library
  is silent by default.
- **add_layer / add_filter are idempotent** (so re-running a notebook cell is safe): the
  dict key is the identity and re-adding an existing key is a no-op that returns the
  existing object — no `_2`/`_3` suffixes. `add_filter`: one filter per (source, column,
  filter type), named `{source}_{col}_{filter_type}`; pass an explicit `filter_name` for a
  different slot. `add_layer`: one layer per name, auto-named
  `{source}_{layer_type}_layer`; to stack several same-type layers give each an explicit
  `layer_name`. MarimoMap also skips the maplibre widget push on a no-op re-add.
- **No larger-than-memory input today.** `add_data()` requires a polars DataFrame in RAM.
  Two mitigations for big inputs: (1) a guard with TWO limits, both raising (unless
  `override_big_data_warning=True`) — `max_input_gb=2.0` guards the BUILD: if the
  estimated input size (`df.estimated_size`) exceeds it, add_data raises instead of
  building (which can exhaust RAM and crash the environment); with `partitions=` the
  LARGEST partition is what's measured, and the error message suggests partition columns
  from a light data scan (`mapso/map/partitions.py: suggest_partition_columns`).
  `max_input_vertices=1_000_000` guards the BROWSER: line/polygon vertex count
  (`helpers.py: estimate_non_point_vertices`, a WKT coordinate-pair count, sampled for
  large columns) drives the size of the GeoJSON pushed on load (the whole dataset is
  rendered at coarsest zoom — the AIS 50k-row example is only 73 MB but 3.1M vertices →
  48 MB of JSON → browser OOM). POINT rows don't count (point renders are bounded by
  binning + the full-res row cap), and the whole input is measured even when partitioned
  (partitioning shrinks build memory, not the rendered payload). (2) `partitions=` bounds the
  build's peak memory to the largest partition + its cascade (the full base table still
  exists briefly for the global scan/classification). The DuckDB connection
  (`spatial_duckdb_connect`, helpers.py) is a plain in-memory `duckdb.connect()` with no
  `memory_limit`/`temp_directory`. True LTM would mean accepting a file path / SQL /
  external relation instead of a DataFrame, making the base table a scan/view, and
  configuring DuckDB spill to disk. (The cascade itself is fine — each level is smaller
  than the one below.) Spatial partitioning (e.g. geohash dirs for VIEWPORT pruning, as
  opposed to column partitioning which prunes on FILTERS) is a designed-for-later
  extension that composes with column partitions.
- The `zooms` schema and all build tables are shared on ONE DuckDB connection per Map;
  `_cleanup_existing_tables` and `spatial_duckdb_connect` drop leftovers on re-add.
- `SUM(INT)` is HUGEINT in DuckDB and the column scan chokes on it — measure sums are
  cast back to BIGINT (see `_group_measure_parts`).
- Timestamp dimensions are stored truncated in aggregated tiles, so range filters are
  widened to whole buckets on tiles (`render_filter_condition`) and counts are scaled by
  a sub-bucket overlap weight (`render_time_weight`); the full-res path keeps exact raw
  conditions. Don't break that split when touching filtering.
- `anywidget` and `maplibre[all]` are pinned in pyproject (`duckdb` is not); use `uv`
  (not pip) for dependency changes so uv.lock stays consistent.
