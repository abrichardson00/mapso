# AGENTS.md

## Overview

`mapso` (PyPI name `mapso`, MIT licence) is a Python map widget for rendering large geospatial
datasets in notebooks (marimo, Jupyter) and apps (Shiny). You hand it data — a dataframe, a file or URL, a SQL query, a DuckDB
relation, an ibis table — and it renders in a MapLibre map that stays fast at every zoom, and
lets you query data back as dataframes based on viewport bounds or drawn polygons.

There is **no HTTP tile server**: tiles travel over the widget's own comm. Data path: any input → one DuckDB
relation (`map/inputs/`) → in-memory DuckDB (spatial extension) → zoom pyramid spilled to
parquet on disk → either vector tiles (MVT, DuckDB's `ST_AsMVT`) the browser requests tile
by tile over the anywidget comm (`render="mvt"`, the default) or GeoJSON pushed over the
same comm (`render="geojson"`; the default in Pyodide). A built pyramid can be exported as
a tile set and shown by a map with no spatial extension at all - including in WASM.

## Public API

Users import one name, `Map`, from the module for their host:

```python
from mapso.marimo import Map    # ui/marimo MarimoMap: itself a reactive marimo element
from mapso.jupyter import Map   # ui/jupyter JupyterMap
from mapso.shiny import Map     # ui/shiny ShinyMap
from mapso import Map           # mapso.map.Map, the plain map (lazy attribute)
```

The classes keep their real names (`MarimoMap`, ...), so reprs, errors, `isinstance`
and the API reference still say which one you have. `mapso.ui.{marimo,jupyter,shiny}`
still work and also export `Map`. Examples and docs use the short paths. In a marimo
notebook that also needs the plain map (15's native tile builder), import it
cell-private (`from mapso import Map as _Map`), or marimo sees two cells defining `Map`.

**Anything a user should not call starts with `_`.** The API reference
(docs/reference/, mkdocstrings with `inherited_members`, so every mixin method shows)
lists exactly the public names. On Map these are: adding data (`add_data`,
`add_dynamic_data`, `add_overture`, `add_tiles`, `read_parquet`, `set_data`,
`refresh`), layers (`add_layer`, `add_*_layer`, `update_layer`, `set_layer_type`,
`layer_control`, `set_tooltip_style`), filters and controls (`add_filter`, `controls`,
`selection_mode_control`), selections (`get_selection`, `get_data_in_bounds`,
`get_data_in_polygons`, `get_clicked_data`, `feature_count`, `on_selection`), hooks
(`on_update`, `on_filter_change`), export (`export_tiles`, `export_pmtiles`,
`export_html`) and `show`/`view_bounds`. Machinery the integrations or tests need
(`_handle_update`, `_is_tiled`, `_selection_scope`, `_debug_summary`, ...) stays private
anyway: tests may call private methods. A new public method is an API decision, so
name it carefully. docs/reference/ui.md lists each integration's class with
`inherited_members: false`, so only what it adds shows. Point it at functions, not
`mapso.ui.marimo.filter_options`: that name is also a submodule, and mkdocstrings then
renders the whole module.

## Commands

```bash
uv sync                 # install (uv.lock is checked in; package installed editable)
uv run pytest           # test suite
uv run python scripts/build_docs.py --serve    # docs site + WASM demos, served like GitHub Pages
uv run zensical serve   # edit the pages with live reload (Studio views won't load: no CORS)
uv run marimo edit examples/08_earthquakes.py   # walkthrough notebooks
(cd js && npm install && npm run build)          # rebuild the map widget's JS/CSS bundle
scripts/check_wasm_extensions.sh                # can mapso build maps in Pyodide yet?
uv run --with playwright python scripts/check_pyodide.py   # run mapso in Pyodide (headless Chromium)
uv run python scripts/check_pyodide.py --serve             # the same, as a page in your browser
uv run python scripts/export_wasm_demo.py                  # examples/08 as WASM page + Studio view
uv run --with playwright python scripts/check_pyodide_range_reads.py temp/roads/z12.parquet  # range reads in Pyodide
(cd ../mapso-example-data && uv run --project ../mapso python ais/build.py)  # example 17's data
uv run --with playwright python scripts/check_vessel_trajectories.py [--shots DIR] [--view]  # 17 in WASM: click, type filter, brush (--view: its dashboard)
uv run --extra jupyter jupyter lab examples/jupyter/earthquakes.ipynb    # the Jupyter example
uv run --with playwright python scripts/check_jupyter.py [shots_dir]     # drive it in JupyterLab
uv run --with playwright python scripts/check_static_embed.py            # PMTiles page renders
uv run --with playwright python scripts/gallery.py [--only ID] [--view]  # docs gallery pictures (missing only)
uv run --extra shiny shiny run examples/shiny/app.py                     # the Shiny example app
uv run --with playwright python scripts/check_shiny.py [shots_dir]       # drive it headless
uv run python scripts/export_shinylive.py                   # it in WASM (shinylive)
uv run --with playwright python scripts/check_shinylive.py [--proxy]     # drive that headless
uv run python scripts/export_jupyterlite.py                              # the Jupyter one in JupyterLite
uv run --with playwright python scripts/check_jupyterlite.py [--proxy]   # drive that headless
```

Packaging: core deps are only what `from mapso.map import Map` needs. marimo is the
`marimo` extra (the wrappers in ui/marimo import it), marimo-studio is in `docs` (the docs
build exports Studio views), Shiny is the `shiny` extra. The dev group includes `docs`: `uv sync`
drops every extra it isn't asked for, so `uv sync --extra jupyter` once removed
marimo-studio and broke the docs build. `docs` is a dependency GROUP, not an extra (it is
the site's build, not something a user installs); dev includes it. The docs site's WASM
demos (08, 17) install the wheel built from the same commit, from `public/`: the
exporter rewrites the `mapso-{version}-py3-none-any.whl` in the staged notebook to the
wheel it built (`with_wheel`), so a version bump needs no edit there. 15 installs mapso
from PyPI.

**Versioning and releases.** The version lives in ONE place, `pyproject.toml`
(`mapso.__version__` reads the installed metadata). 0.x semver: a minor bump (0.2.0) for
features or anything breaking, a patch (0.1.1) for fixes. Release: on `develop`, `uv
version --bump minor|patch`, move CHANGELOG.md's Unreleased section under the new
version, merge to `main`. .github/workflows/release.yml runs on every push to main: when
the version has no `vX.Y.Z` tag yet it runs the tests, builds, publishes to PyPI by
Trusted Publishing (no token), then creates the tag and a GitHub release. A push that
leaves the version alone (docs only) releases nothing. A push to `main` also deploys the
docs (docs.yml). The tile-set
format (`tileset.json`'s version, `BUILD_FORMAT_VERSION`) is versioned separately:
note a change to it in the changelog, since hosted tile sets (mapso-example-data) must
stay readable by the released version. The sdist carries `src/mapso` and the top-level
docs only (`[tool.hatch.build.targets.sdist]`), not js/node_modules or data.
.github/workflows/tests.yml runs ruff and pytest on Python 3.11 and 3.14.

- Tests: pytest, `testpaths = ["tests"]`, `pythonpath = ["tests"]` so the shared
  `tests/testutil.py` helper imports from any test folder.
- Examples are marimo notebooks. Their data is public and comes from
  `examples/example_data.py`: `dataset(name)` returns a local GeoParquet path, building it
  from its source on first use. The small sets (ports, countries, earthquakes) are
  committed in `data/` and back the tests; the large ones (Overture roads/land use for
  the Benelux, a day of NOAA AIS, Australia's population grid) are built into
  `data/large/` (gitignored). `uv run python examples/example_data.py all` prefetches.

## Repository layout

```
src/mapso/
  map/
    map.py            Map core: sources + layers + filters + view state (mixins)
    mixins/           data (add_data/selection state), layer_api, filtering, controls
                      (Map.controls(), crossfilter counts), selection, interaction
                      (view updates + render cache), widget
    controls.py       filter <-> control bindings (wire conversion, crossfilter SQL)
    inputs/           everything add_data accepts, reduced to one DuckDB relation:
                      base.py (the DataInput protocol), frames.py, files.py, duckdb.py,
                      ibis.py, geometry.py (the geometry resolver), fingerprint.py
                      (cache fingerprint tiers), guard.py (the big-input guard)
    sources/          source.py (base), parquet/ (the unified source, one module per
                      responsibility: layout, cache, build, classify, stats, storage,
                      render), parquet_source.py (a re-export shim for the old import
                      path), dataframe_source.py, dynamic_dataframe_source.py,
                      overture/ (Overture Maps: catalog.py STAC client, schema.py
                      per-theme specs, source.py OvertureSource)
    layers/           circle, point, fill, fill-extrusion, line, heatmap, text
    filters/          multi_select, range (server-side or client-side)
    helpers.py        spatial_duckdb_connect, WKT/bounds conversions
    remote.py         remote tile reads: URL scheme -> DuckDB extension (httpfs/azure),
                      lazy INSTALL/LOAD, URL join
  simplification/     zoom plans: policies/ (DensityPolicy default, LegacyPolicy,
                      NoSimplification) + backends/ (compute engines that execute a
                      plan: DuckDB today, e.g. Spark SQL + Sedona later)
  widget/             MapWidget: mapso's own MapLibre anywidget (widget.py) + the synced
                      filter controls (controls.py: RangeControl, CategoryControl,
                      SelectControl) + their built bundles (static/widget.js, widget.css,
                      controls.js, controls.css - built from js/, committed)
  marimo.py, jupyter.py, shiny.py
                      the public import paths: each re-exports its integration's map as
                      `Map` (see **Public API**)
  ui/marimo/          MarimoMap + filter_options (controls as reactive marimo elements,
                      synced_select) / layer_options (the synced layer control)
  ui/jupyter/         JupyterMap (auto-refreshing selection output)
  ui/shiny/           ShinyMap (shinywidgets; map events as reactive values)
  synthetic.py        seeded synthetic datasets for tests/benchmarks
examples/             marimo notebooks
tests/                pytest suite
docs/                 Zensical site (zensical.toml; deployed by .github/workflows/docs.yml);
                      docs/demos/{name}/ and docs/studio/{name}/ are exported WASM demos
                      (gitignored, scripts/build_docs.py); stylesheets/tokens.css is the
                      brand theme shared with the Studio views
examples/studio/      marimo-studio views of example notebooks ({notebook}/{view}/)
examples/deploy/      Dockerfile serving a notebook with `marimo run` (port 7860, HF Spaces)
data/                 example datasets: small committed GeoParquet (also used by tests);
                      data/large/ is built by examples/example_data.py (gitignored)
CHANGELOG.md          release notes (see **Versioning and releases**)
```

## Architecture: inputs (any input -> one DuckDB relation)

`add_data(name, data, ...)` accepts anything `mapso/map/inputs/resolve()` can dispatch on:
a polars (eager or lazy) / pandas / geopandas / pyarrow frame; a path, glob, directory or
URL (CSV, parquet/GeoParquet, JSON, or GDAL vector formats via `ST_Read` — local, http(s),
s3, gs, az); a SQL query string or the name of a table on the map's connection; a
`DuckDBPyRelation`; `(connection, 'table')`; an ibis table on any backend.

Each becomes a `DataInput` (inputs/base.py) exposing **one FROM-able fragment**,
`from_sql(con)`. Everything downstream of it — the guard, the fingerprint, geometry
detection, partition validation, the base table — is SQL over that fragment, so **no input
has to exist as a frame in memory**. A frame registers itself as a view; a file becomes a
`read_parquet(...)`/`read_csv_auto(...)`/`ST_Read(...)` call. An ibis table is the one
input that must cross a process boundary: it executes on ITS backend and arrives as Arrow,
which DuckDB registers as a view — so the map needs no driver or credentials for the source
database, only ibis does. The pull is lazy (nothing moves until the pipeline reads rows),
and `add_data(version_column='updated_at')` makes the freshness check a single
`SELECT count(*), max(col)` on the database with no pull at all.

**Geometry** (inputs/geometry.py) is resolved to ONE SQL expression yielding EPSG:4326
`GEOMETRY`, in preference order: an explicit `geometry=` hint (a column name, a
`(lon, lat)` pair, or a hand-written `GeometrySpec`); a column already typed GEOMETRY; a
conventionally named column decoded by type (BLOB → WKB, VARCHAR → WKT/GeoJSON/hex-WKB/H3
by sniffing values, STRUCT → GeoJSON, integer → H3 cell); any VARCHAR column whose sampled
values all parse as WKT; lat/lon pairs (aliases, prefixed pairs like `pickup_lat`/
`pickup_lon`, `x`/`y`), range-checked on a sample so a column merely named `lat` full of
ids is rejected. Two prefixed pairs with a start/end vocabulary become a LINESTRING.
`crs=` wraps the result in `ST_Transform` (4326 is no longer silently assumed). Every
decision is logged and the "nothing matched" error lists what was rejected and why. This
replaced `preprocess_df`, which rewrote a polars frame and ran twice on partitioned
builds; the expression is now applied once, in the base table's projection, alongside the
derived `centroid`/`area`/`geom_type` columns and date parsing.

**Freshness** (inputs/fingerprint.py) has three tiers, cheapest honest one wins:
`content` (`COUNT(*)` + `SUM(hash(row))` in SQL — DuckDB's hash is process-stable, unlike
Python's salted builtin, and summing makes it order-independent, which is right because
every tile comes from a GROUP BY); `metadata` (file list + size/mtime, or query text +
row count + optional version column) for inputs above `FINGERPRINT_CONTENT_MAX_ROWS`;
`explicit` (`add_data(fingerprint='v3')`). The tier is recorded in the string's prefix and
lands in the manifest. `Map.refresh(name)` re-evaluates the fingerprint and rebuilds only
on a change — the DB-update check — and `add_data(refresh='auto'|'always'|'never')` does
the same at build time.

## Architecture: dynamic sources

`add_dynamic_data(name, data=None, selected_by=...)` + `set_data(name, data)`: a
`DynamicDataFrameSource` (sources/dataframe_source.py), no pyramid. Each `set_data`
resolves the input like add_data, keeps it as a table on the map's connection
(`_mapso_dynamic_{name}`: the columns + `geom` + `centroid` GEOMETRY) and pushes the whole
GeoJSON to every layer on it, so keep it small. The table is what selections read: the
source offers `selection_sql`/`table_to_fetch`/`get_full_resolution_data`/`get_data`
like a built one, `_selection_source` accepts anything with `selection_sql`, and
`get_data_in_bounds` reads it directly at either resolution (there is one). Cached
polygon selections are rebuilt on `set_data`. Filters are not supported on it.
`set_data` before `show()` only stores the data: `_populate_maplibre_map` pushes it when
the widget is built (it used to raise on the missing `self.m`). An empty source's
GeoJSON is an empty FeatureCollection, not `{}` (MapLibre rejects `{}`).
`add_dynamic_data` returns a `DynamicData` handle (`.set_data`, `.clear`; mixins/data.py)
so a marimo cell can write a layer without naming `m` (see **Reactivity in marimo**).
Empty data KEEPS ITS COLUMNS: an input with no rows becomes an empty table with the
input's columns (geometry can't be detected from zero rows, so every column is kept
but the names the source derives, `_DERIVED`), and `set_data(name, None)` /
`handle.clear()` empties the table keeping the columns it has. It used to
become a bare `geom`, which dropped every column a layer was styled or labelled by.

**Without spatial (Pyodide)** a dynamic source runs on shapely (`source.spatial` is
`helpers.spatial_available()` at construction): `detect_geometry` (the resolver's
detection, which reads only plain sample values - `resolve_geometry` is it plus
`ensure_spatial`) picks the geometry, `shapely_geometry.wkb_sql(spec)` turns the spec into
a WKB expression over arrow UDFs (`mapso_wkt_to_wkb`, `mapso_point_wkb`, ...), and the
table stores core DuckDB `GEOMETRY` (`ST_GeomFromWKB` is core), so `selection_sql()`
returns `ShapelySelectionSQL` and selections work as on a tile set. H3, `crs=` and custom
expressions raise there. `area` is NULL on that path (no geodesic area).
tests/test_dynamic.py runs every test both ways (`spatial_available` monkeypatched).
The column stats scan a TEMP TABLE, never a polars frame registered back: in Pyodide
polars' `to_arrow()` panics ("capacity overflow", polars-arrow mutable_values.rs) - so
`con.register(name, polars_frame)` is a WASM bug waiting to happen anywhere.

**What a tile-set map imports matters in WASM.** A compiled library's WebAssembly lives
outside the Python heap: measured in Pyodide, polars costs ~330 MB of tab memory,
matplotlib ~70 MB, duckdb ~340 MB, pyarrow + numpy ~400 MB (08 in edit mode: ~3.75 GB
for the tab, which phones don't have). So the render, stats, classify and GeoJSON paths
read relations with `fetchall` (`stats.fetch_columns`: column -> list; a histogram is
`{col: [...], "count": [...]}`, `distinct_values` a list, `data_schema` a dict of column ->
type name), never `.pl()`, and colours come from `map/colors.py` (matplotlib's
`to_hex`/`to_rgb`, `ListedColormap` and `from_list` blends reimplemented, same values -
tests/test_colors.py checks them against matplotlib when it is installed), not
matplotlib, which is no longer a dependency. polars stays a dependency (a user's `.pl()`)
but is imported only for a polars input. tests/test_tileset.py checks a tile-set map
imports neither. shapely can't follow: in Pyodide it turns every tile set render's WKB
into GeoJSON (`_wkb_to_geojson`). The demo notebooks keep to it too (08 sums its
selection in SQL, 17 uses `fetchall`/`fetchone`): one `.pl()` in a cell imports polars.

`Map.read_parquet(path_or_url)` is a lazy relation on the map's connection for the
queries you `set_data` (`trajectories.filter(f"mmsi = {x}")`); a URL goes through
`remote.readable_path` (httpfs natively, range_fs in Pyodide - FileInput uses it too),
so a filter on the column the file is sorted by fetches the footer and one row group. A
list of files works too (a web server can't glob), with `hive_partitioning=True` for
`{col}={value}/` paths. examples/17_vessel_trajectories.py is the worked example: its base
layer is a URL tile set of every vessel's last 2 hours of trajectory (lines, a pyramid, teal
fading and thinning back in time by `opacity_by`/`width_by="minutes"`; the selection
draws on top in solid pink - faded too, five days were mostly invisible);
click a trajectory (selection is click only - the map has `draw=False`, so no polygon
tool), take the nearest vessel, look it up in a small mmsi-sorted `vessels.parquet`, fetch
its five days of trajectory once into a TEMP TABLE, and refill a trajectory line layer and
a dot + label layer (`add_text_layer(offset=, halo=)`) from it for a time window brushed on
a `synced_range` histogram (a dynamic source has no `add_filter`; the bars switch to the
vessel's km per hour with `set_bars`, and `synced_range(snap=True)` snaps the brush to
whole hours), and `m.layer_control()`. The notebook shows its controls above the map and
the clicked vessel's cells below it. Each widget (the map, the type
filter, the histogram, the layer control) is shown by a cell of its own (`map_view`,
`type_filter`, `time_window`, `layer_style`), so its marimo-studio dashboard
(examples/studio/17_vessel_trajectories/dashboard, laid out like 08's) can place each;
the dashboard's header tiles read `vessel_overview`, a JSON-safe dict the card cell
returns. The click comes from
`m.selection_state("recent", "click")` and the layers are written through the
`add_dynamic_data` handles, so no cell but the map's and the layout's names `m`: each
re-runs only on what it reads (a click, the brush), with no hand-kept caches. The
notebook is meant for readers who aren't fluent in Python: its files are named views
(`m.read_parquet(...).create_view("vessels")`) and every data step is plain SQL on them
(no `.project()`/`.filter()`/`.sql_query()` chains); keep it that way. The click cell
both finds the vessel and copies its five days into `vessel_trajectory`, so the draw
cell (which depends on `vessel`) always runs after the table exists. A
`vessel_group` multi-select filter (`add_filter(label=)`) sits above the layer control;
selections honour filters and a filter change bumps the selection key, so the click is
re-resolved among the ticked types (widening the filter can switch to a nearer vessel of
another type). `set_data` re-syncs the layer control
(the source's columns changed), and `layer_state` keeps a column a layer grades or
labels by in its options even when the current data's stats lack it (an empty first
frame: a source added with no data has no columns until its first `set_data`). A text
layer's `text_by` is always `["get", col]`, even when the source's stats lack the column
(the same never-set source), since a null `text-field` made MapLibre reject the layer for
good ("Cannot style non-existing layer" on every later update).

**The "latest" selection** (mixins/selection.py): `Map` stamps each selecting gesture
from one counter (`_gesture_order`: a click; drawing, editing or deleting a polygon, in
`_handle_update`), and `_latest_selection_mode(source)` is the source's mode with the
highest stamp - None before either, and after the last polygon is deleted (that delete is
the latest gesture and leaves nothing selected, even with an earlier click).
`get_selection(source, "latest")` reads it (no rows when None). `on_selection` and
`_selection_key` (the selection's change key: mode + click point/polygons/viewport +
`_filter_version`, which `_after_filter_change` bumps) live on Map, shared by JupyterMap
(`selection_output`) and `MarimoMap.selection_state` (ui/marimo/filter_options.py: a
`mo.state` of `Selection(mode, data)`, set by an `on_selection` callback; created once
per source/mode/resolution). The callback still receives a relation, not a `Selection`.

## Architecture: the build cache

Every parquet-backed source shares one cache (`ParquetSource`, `manifest.json` in
`_src_dir`). A previous build is reused only when BOTH still match:

- `_data_fingerprint(data_input)` - a hash of the INPUT DATA, delegated to the input
  object (see **Architecture: inputs** above: a frame hashes its rows, a file its
  size/mtime, a query its text + row count). Anything weaker silently serves tiles built
  from different rows. Row hashes are SUMMED, so input order is ignored - it cannot change
  the output, since every tile comes from a GROUP BY and the parquet is written ORDER BY
  location.
- `_build_signature()` - everything else that changes the build: the policy's RESOLVED
  attributes (so tuning mapso.config's calibration constants invalidates correctly), the
  dimension options, parse_dates, partitions, source class, persist_full_res.

The signature also carries `BUILD_FORMAT_VERSION` (cache.py). **Bump it whenever the build
CODE changes what a build writes for the same data and options** (tile columns, their
types, the cascade SQL): the rest of the signature only sees inputs and options, so a
persisted cache from older code would otherwise keep being reused - e.g. tiles whose DATE
buckets were still TIMESTAMP, which then broke the stats scan on a cache hit.

Use `hashlib` (or DuckDB's `hash()`), never Python's builtin `hash()`, anywhere in a
fingerprint: Python randomises string hashing per process, so a builtin hash differs every
run and the cache never hits - which is exactly the case a notebook restart exercises.

The cache is live only where tiles PERSIST (`persist_parquet_files` or `parquet_dir`);
the default throwaway `mkdtemp` is a new directory per run, so `_cache_is_usable()` is
False and every call builds. The fingerprint is still taken for a throwaway build
(`_built_fingerprint`, in memory), so `Map.refresh()` / `is_stale()` work without
persisting - they used to return False unconditionally, so refresh never rebuilt. `rebuild=True` forces a build. On a hit the cascade, the
export and the in-memory tables are all skipped, so the manifest must carry everything
downstream needs (zoom levels, zoom plan, column classification, partition types) and
`scan_columns` reads parquet via `_scan_sources` instead of the in-memory tables.

Subclass hooks: override `_data_fingerprint` when there is no input object at all
(`OvertureSource` returns release + theme/type + bbox + part-file digest, a true content
hash because a release is immutable), and `_is_local_cache_file` when a `_parquet_files`
entry is not a file on disk.

## Architecture: the Overture source

`add_overture(name, theme=..., bbox=...)` (mixins/data.py) builds an `OvertureSource`
(a `GeoParquetSource` subclass) that reads Overture Maps' public GeoParquet without
copying it. It splits by resolution:

- **Full resolution is never stored.** `_parquet_files['full']` holds the sentinel
  `OVERTURE_REMOTE`; `_read_sql` expands it per viewport into
  `read_parquet([<intersecting part files>])` wrapped in a flattening projection
  (`bbox.xmin AS xmin`, `geometry AS geom`, `names."primary" AS name`, ...). Overture's
  geometry is already a DuckDB `GEOMETRY`, which is why GeoParquetSource's existing
  read/selection hooks work unchanged - the adapter is one SQL projection.
- **Coarse zooms come from a local pyramid** built once over `bbox` by the ORDINARY
  cascade (nothing about tile building is Overture-specific) and cached in
  `temp/{name}/`, one directory per source name, reused via the shared build cache above
  (`_data_fingerprint` = release + theme/type + bbox + part-file digest;
  `_build_signature` adds the build-affecting OvertureStorage fields and the projection).
  Render-time guard thresholds are deliberately excluded, so tuning them keeps the pyramid.
  A different bbox pulls different rows, so it is different data and rebuilds.
- The cutoff between them is just `max_zoom_simplified`, clamped to
  `OvertureStorage.stream_cutoff_zoom` (default 12 - deeper levels approach full
  resolution, which streaming already covers, so they mostly cost disk; `None` hands the
  choice back to the policy). `full_res='local'` also spills full resolution to disk,
  `tiles='none'` skips the pyramid entirely.

**Freshness.** Caching is safe because the fingerprint names the release, and a release's
contents are immutable: anything under
`release/{id}/` is a fixed set of files. What must never be cached is the STAC ROOT
catalogue, since it is the pointer to what "latest" means - `resolve_release` re-fetches it
every run with `ttl=0` (8KB, ~0.03s). A new Overture release therefore changes
`self.release`, which no longer matches the manifest, which rebuilds the pyramid. Full
resolution is never cached at all (it streams). `_fetch` falls back to a stale cached copy
when the network fails, so re-fetching every run does not make flaky connectivity fatal.

**Which files a viewport needs** comes from Overture's STAC catalogue (`catalog.py`):
`collection.json` carries one bbox per part file in the same order as its `item` links
(since release 2026-10-21.0 preceded by the collection's OVERALL extent, as STAC
specifies - `part_bboxes` drops a leading box that contains the rest and checks the item
hrefs are in part order), and the S3 bucket listing maps each `part-{NNNNN}-` index to its
object key in one request - so no per-item JSON is ever fetched. Two cached HTTP requests then answer every
viewport offline. A London viewport reads 2 of 512 buildings files: ~7s instead of ~112s.

**The streaming guard** (`_can_read_raw`): a viewport touching more than
`max_stream_files` files, or wider than `max_stream_area` square degrees, does not stream.
It falls back to the finest local tile (or renders nothing when `tiles='none'`), and sets
`streaming_blocked` for a UI to surface. Zoom is deliberately NOT the test - the same zoom
covers different ground on different sized widgets - and neither is the summed row count,
which is a true upper bound but a poor predictor (a London buildings viewport bounds at
9.9M rows and streams in 7s; a whole-world divisions viewport bounds at 1.1M and takes
31s). The guard is applied in `plan_render` (before the selective-filter COUNT),
`_budgeted_source` (before raw joins the candidates) and `build_relation` (the last line
of defence, since a source with no tiles has no coarser fallback).

**Theme specs** (`schema.py`) declare the flattening projection and the
dimension/measure/passthrough split per `(theme, type)`. A new release can change the
schema (2026-10-21.0 dropped places' `categories` struct; `taxonomy."primary"` replaces
it) - the first symptom is a Binder Error on the projection when the pyramid rebuilds, and
`collection.json`'s `table:columns` lists the current columns. Declaring roles replaces
`_classify_columns`' `COUNT(DISTINCT)` probes, which are impossible against 2.5 billion
rows. Keep dimensions LOW cardinality: they are the tile group key, and a high-cardinality
one fragments every spatial bin down to single features (using `categories.primary`, ~1,500
values, made a London places extract 180MB and left the finest tile holding every row;
`taxonomy.hierarchy[1]`, 13 values, fixed it).

**Trade-off to know:** streaming full resolution costs the selective-filter fallback. A
filter narrowing to one feature can't be rendered exactly from a viewport too wide to
stream, because the guard blocks the full-res read that would find it.
`OvertureStorage(full_res='local')` buys that back at the cost of disk.

## Architecture: how a source is built

`add_data()` (mixins/data.py) resolves the input (see **Architecture: inputs**), then
builds one `ParquetSource`. `storage=` selects a `GeometryEncoding` (sources/parquet/
storage.py), NOT a class — there is a single source class:
- `"geoparquet"` (DEFAULT) → `WKB`: geometry stored as native WKB `GEOMETRY` (standard
  GeoParquet, compact, GDAL/QGIS-interoperable).
- `"parquet"` → `GEOJSON_TEXT`: geometry stored as GeoJSON text (legacy).
- `"auto"`/omitted → the default. An unknown value RAISES (`resolve_encoding`); it used
  to fall through to the default silently. `GeoParquetSource` survives only as an alias.

`ParquetSource` lives in `sources/parquet/` — one module per responsibility: `layout.py`
(`SourceLayout`, exactly what the manifest serialises), `cache.py` (the build cache),
`build.py` (the pipeline below, as named timed steps), `classify.py`, `stats.py`,
`storage.py` (read/write + geometry encoding), `render.py`. `parquet_source.py` is a
re-export shim for the old import path. Its `__init__` runs the whole build:
1. `CREATE TABLE {name}` in the shared in-memory DuckDB, as ONE projection over the input
   relation: the resolved geometry expression → `geom`, plus `centroid`/`area`/
   `geom_type` and date normalisation (explicit `parse_dates` or auto ISO detection) in
   the same pass — no per-column `ALTER TABLE`, which used to have to precede the RTREE
   index. Then the RTREE index on `geom`.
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
    (per-source: `DensityPolicy(target_bin_px_nonpoint=...)`; 1 px for points, 2 px for
    lines/polygons — line-heavy datasets may want it coarser still, since a small bin
    merges almost nothing for features far bigger than a px). Placement is
    centroid for points, bbox-center for lines/polygons (a centroid can fall outside its
    own geometry), so `lon_bin`/`lat_bin` are family-local grid indices — never compare
   them across families. An optional per-group detail budget
   (`MAX_FEATURES_PER_BIN` / `DensityPolicy(max_features_per_bin=N)`) keeps only the N
   LARGEST members of each group (ST_Length for lines, ST_Area for polygons) in the drawn
   union; counts and measures still cover ALL members, so feature conservation and
   density encoding stay exact. Above the base level a member is a whole multi-part union
   of the level below, so each member is ALSO trimmed to its N largest parts there:
   ranking members alone kept every part all the way up (Overture roads: 5.9M parts at
   z4, 10 MB tiles taking 3-4s each; trimmed, ~1 MB in 0.2s).
5. `scan_columns`: per-column stats (min/max, ≤500 distinct values, histograms,
    quantiles, default filter types) + geometry-type counts.
6. `_export_parquet` → `_drop_tables`: every in-memory table is dropped; renders read
    only from parquet.

**Partitioned build** (`add_data(partitions=[...])`, for large inputs): the zoom plan and
column classification are computed GLOBALLY on the full base table, then the table is
dropped and each existing (col1=v1, col2=v2, ...) combination is built ONE AT A TIME —
a `WHERE` on the input relation (not a retained frame) → same cascade (global plan) →
written to its own hive directory
`{parquet_dir}/{name}/{col1}={v1}/{col2}={v2}/full.parquet, z{z}.parquet` → tables
dropped → next partition. Peak build memory is the largest partition + its cascade, not
the whole dataset. Partition columns are FORCED to be dimensions (cardinality ≤
`dimension_max_cardinality` enforced), which is the invariant that keeps tile groups from
colliding across partitions: the union of the partition files is exactly the
 unpartitioned build. Partition columns are hive metadata — NOT written into the files
 (`_write_parquet` excludes them); validation rejects nulls, high cardinality, and
 path-unsafe values (see `mapso/map/partitions.py`). A re-add wipes `{name}/` first, so
 stale `{col}={value}` dirs from a different partitioning can't leak into the globs.

**Remote tiles** (`add_data(parquet_url=...)`): the source's tiles can live on http(s)
(DuckDB `httpfs` extension) or Azure Blob Storage (`az://`/`abfss://`, its `azure`
extension; s3:// and gs:// also work) instead of local disk. The tiles must already exist
at the URL (built by the same pipeline from the same df + options — the URL is the tile
directory itself). The build stops after step 3: no cascade, no local export — zoom
levels are derived from the finalised plan (the same set `build_zoom_tables` would
produce) and `_parquet_files` point at the remote files, so every render/selection/filter
read streams from the URL through the usual `_read_sql` choke point. The extensions
install/load lazily on first remote use, so local-only maps stay offline. The initial
render is the first real remote read, so a missing file / bad auth / mismatched tile set
fails at `add_data` time. Partitioned remote tiles need az:// (or s3/gs) — a plain http
server can't serve the partition glob (no directory listing). Remote *writes* are not
wired up (the export/partition housekeeping assumes a local dir), though `COPY TO az://`
is supported by the azure extension — a natural follow-up.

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

What reaches the browser (render.py `build_relation`): an aggregated tile is re-aggregated
per screen bin, and there LINES are `ST_Collect`ed (parts dumped first, so it stays a
MULTILINESTRING), never `ST_Union_Agg`ed - a union nodes crossing lines into 2-point
segments and multiplies the vertices (AIS: 812k in the tile -> 2.9M, 141 MB of GeoJSON;
collected: 42 MB). Polygons keep the union. All GeoJSON goes through `storage.geojson_sql`,
which trims coordinates to `config.GEOJSON_DECIMALS` (6). A filter that keeps every row
(`Filter.is_noop()`: a range still spanning min..max, a multi-select with everything
selected - i.e. a filter as created) is left out of the filter SQL and the cache signature,
so merely adding a filter doesn't trigger the selective full-res fallback (raw,
unsimplified features).

Render-cache hysteresis lives in mixins/interaction.py: world regime (coarsest tile,
whole-world dataset held once on the layer) vs dynamic regime (buffered-viewport
superset, `render_buffer_fraction=0.2`, refetch only on `zoom_hysteresis=1.0` zoom moves
or viewport escape). A zoom move only counts when it changes what is fetched: the
zoom-matched tile level changed, OR the last fetch was downgraded by the feature budget
(`state["plan"] != source.path_for_zoom(zoom)`). The second test matters past the pyramid
top, where every zoom maps to the same "full-res" level: without it a dense viewport
downgraded to the top tile (Overture buildings over London at z12) was held through every
zoom-in, since the shrinking viewport never leaves the buffered bounds either.

**Selection**: sources added with `selected_by=["bounds", "polygon", "click"]` return
lazy DuckDB relations (`get_selection(source, mode)`, or per mode `get_data_in_bounds()`,
`get_data_in_polygons()`, `get_clicked_data()`); materialize with
`.pl()`/`.df()`. In marimo, cells calling these re-run on every map interaction.
`get_data_in_bounds()` streams every raw feature in view by default
(`full_resolution=True`, like the other selections; `get_full_resolution_data`,
bbox-pruned, no feature budget), while `get_data_in_bounds(full_resolution=False)` is
the render relation (one row per screen bin, dimensions collapsed to the bin's dominant
value - fine to draw and to total by `n_geoms_aggregated`, wrong to group by), cheap at
any zoom over really big or remote data (02, 12 and 15 use it). The default was False
until the selections' defaults were made consistent. The full-res read must not go
through `get_data`, whose render budget silently stepped a dense
viewport to a coarse tile (4.6M road segments came back as 4k bins).
`get_clicked_data()` (selected_by="click") resolves the LAST map click to the data row(s)
at the cursor: the maplibre `clicked` event only carries the lng/lat (the rendered feature
itself isn't exposed by the widget), so the feature is identified with a spatial pick on
the data - features within a pick radius of the click point, nearest first, honouring all
active filters. The default radius is `CLICK_TOLERANCE_PX` (10) screen pixels at the
click's zoom (a few km zoomed out, a few metres zoomed in); pass `within_meters=` to
override. Like the other selections it's lazy and has a `full_resolution` flag (default
True = underlying raw data, False = current-zoom aggregation).

## Architecture: the map widget

`Map.m` is a `mapso.widget.MapWidget`, NOT py-maplibre's `maplibre.ipywidget.MapWidget`
(py-maplibre is still used for its `Layer`/`GeoJSONSource`/basemap models, which the
widget accepts and serialises). It replaced py-maplibre's widget because that one only
works when its output is shown once, immediately, somewhere visible:
- it builds the MapLibre map on a DETACHED div, so the map measures 0x0 and never
  recovers if the host lays the output out late
- sources/layers/data reach the browser as one-off messages, lost by any view that mounts
  after they were sent or mounts twice
marimo-studio views do both of those things.

- **Python owns the state.** Sources (with their CURRENT data), layers (paint/layout/
  filter kept up to date), tooltips, projection, controls and draw live on the widget. A
  view sends `{"type": "ready", "view": <id>}` once its style has loaded, and Python answers
  with a full `snapshot()` addressed to that view. Every mutation is also broadcast as an
  `op` for live views, but an op is never the only copy of anything, so add/display order
  does not matter (no `_rendered`/message-queue juggling).
- **The map is created only once its container is in the document with a real size** (a
  ResizeObserver creates it, then calls `map.resize()` on every change).
- **The MapLibre origin patch** (js/build.mjs): MapLibre's worker actor drops messages
  whose `location.origin` differs from the sender's. In a sandboxed iframe without
  allow-same-origin (how marimo-studio serves views) the page reports `http://host` and
  its blob workers report `null`, so the style never loads: a blank map with NO error.
  The build rewrites those checks to `self.origin`, and fails loudly if a MapLibre upgrade
  changes the number of occurrences.
- **A lost WebGL context** (display sleep, GPU process restart, a backgrounded tab) is
  restored by MapLibre 5.3 with its old tiles still "uploaded" to the dead context: a
  blank map - basemap and data - after the page sat idle. `reloadAfterContextLoss`
  (js/src/index.js) clears every source's tiles (and the image atlas) on
  `webglcontextrestored` so they load again. It uses MapLibre internals
  (`style.sourceCaches`, `clearTiles`, `_update`): re-check after an upgrade by losing
  the context with `WEBGL_lose_context` in a page.
- `Map(draw=False)` leaves out the polygon draw tool (mapbox-gl-draw), for a map whose
  sources aren't `selected_by="polygon"` (17). The JS already handles a map without it.
- `Map(map_options={...})` passes extra MapLibre options straight to `new
  maplibregl.Map` (camelCase, over mapso's style/bounds). `{"cooperativeGestures":
  True}` makes a map in a scrolling page let a plain scroll pass to the page (zoom on
  Ctrl/Cmd + scroll or a pinch). 08 deliberately does NOT set it: the map captures the
  scroll.
- A map click is sent as `clicked` only when mapbox-gl-draw is idle (`simple_select`)
  and the click is not on a drawn shape: every vertex of a polygon being drawn used to
  arrive as a click too, so a notebook selecting on clicks re-selected at each vertex.
- mapbox-gl-draw is pinned to 1.4.3: 1.5's styles use a data expression in
  `line-dasharray` that MapLibre 5.3 rejects.
- Tooltips are `{{ column }}` templates (values HTML-escaped). There is no mustache.
- Rebuild after touching `js/`: `cd js && npm install && npm run build`. anywidget reads
  `_esm` at import time, so restart the kernel/server to pick a new bundle up. The build
  writes two bundles: the map (js/src/index.js, MapLibre included) and the controls
  (js/src/controls.js, dependency-free) so a dashboard of controls does not load MapLibre
  per control.

## Architecture: vector tiles (render="mvt")

`Map(render=...)` sets the default - `"mvt"`, or `"geojson"` where spatial is unavailable
(`mixins/tiles.py: default_render`) - and `add_data(render=...)` / `add_overture(...)` /
`add_tiles(...)` override it per source. It is a RENDERING choice, not a different source:
both modes draw from the same pyramid, and the build cache ignores it. Tests of the
GeoJSON machinery (render cache, world cache, pushed payloads) pin `Map(render="geojson")`.

- **The tile read** (`sources/parquet/tiles.py`, `TileMixin.tile_mvt(z, x, y, ...)`) is the
  GeoJSON render with the tile's bounds as the viewport: `plan_render` (pyramid level,
  feature budget - `TILE_FEATURE_BUDGET` per tile instead of `RENDER_FEATURE_BUDGET` per
  viewport - and the selective full-res fallback) + `build_relation(geometry="geom")`, then
  `ST_Transform` to 3857 + `ST_AsMVTGeom` (clip/quantise to `MVT_EXTENT`, `MVT_BUFFER` past
  the edge, read with a matching bbox pad) + `ST_AsMVT`. Each tile carries two MVT layers,
  concatenated (an MVT is a list of layers): `features`, and `centroids` (one point per
  feature, half-open tile bounds so each lands in exactly one tile) for circle / heatmap /
  text layers (`layer.use_centroid`). ST_AsMVT only encodes VARCHAR/FLOAT/DOUBLE/INTEGER/
  BIGINT/BOOLEAN properties: the rest are cast (timestamps to ISO text). An empty tile is a
  valid empty MVT. `ST_AsMVTGeom` is wrapped in `TRY` with a `ST_MakeValid` retry:
  snapping a valid polygon to the tile grid can make GEOS throw (TopologyException), and
  one such feature used to fail the whole tile (an empty square on the map) - most coarse
  tiles of Overture land use.
  Every `ST_AsMVTGeom` call goes through `_as_mvt_geom`, a `CASE WHEN geom IS NOT NULL`
  guard: DuckDB spatial 1.5.6 misreads a NULL geometry sharing a vector with real ones
  ("Unsupported geometry type <random n>"), and a zero-length line's NULL centroid did
  exactly that to one AIS tile off San Diego.
- **Transport: no HTTP server.** A tiled source is ONE shared vector source on the widget,
  id `{name}_tiles`, tiles `mapso://{name}_tiles/{z}/{x}/{y}?v={version}`
  (`mapso.widget.tile_url`). The JS registers a MapLibre protocol for `mapso://`; MapLibre's
  protocol registry is page-global while comms are per view, so each view rewrites the URLs
  to `mapso://{view id}/...` and the handler routes a request to its view, which sends
  `{"type": "tile", id, source, z, x, y}`; Python (`MapWidget.tile_handler` =
  `Map._serve_tile`) answers with the MVT as a binary BUFFER (no base64/JSON) tagged with the
  id. Every view hears every reply; only the asker has the id pending. An error reply
  resolves to an empty tile (MapLibre would otherwise retry). It works wherever the comm
  does - including a Pyodide kernel, where the comm is in-process.
- **No pushes on a view change** (`_tiled_view_update`): MapLibre fetches, caches and
  drops tiles itself; the buffered-viewport/hysteresis/world-cache machinery is skipped,
  and no whole-world GeoJSON is built at add_data time (`_setup_render`). Only the bounds
  selection follows the viewport (zoom-matched level, lazy).
- **A server-side filter change** (and `_push_world_cache`, e.g. after `refresh()`) bumps
  the source's tile version (`_invalidate_tiles`): a new URL via `set_tiles`, so every view
  drops its cached tiles and refetches. The widget's source spec carries the new URL, so a
  late view does too. Python keeps an LRU of recent tiles keyed by version
  (`TILE_CACHE_SIZE`), since a second view asks for the same tiles.
- Client-side filters (`set_filter`), selections, tooltips and synced controls work as for
  a GeoJSON source - none of them read the pushed data.

## Architecture: the spatial extension is loaded lazily

`spatial_duckdb_connect` (helpers.py) no longer loads spatial: `Map()` costs nothing and a
map that only shows a tile set never loads it. `helpers.ensure_spatial(con)` (idempotent,
a WeakSet of connections) loads it where ST_* is first needed: `add_data`, the
ParquetSource / OvertureSource / DynamicDataFrameSource constructors, `resolve_geometry`,
the vertex guard, `DuckDBBackend`, `tile_mvt`, and the three selection builders. DuckDB does
NOT auto-load spatial for an ST_* call (a CatalogException), so a new code path that runs
ST_* SQL must call it too - or the bug shows up only on a fresh connection. In Pyodide it
raises a RuntimeError naming the tile-set route. The viewport bounds are parsed in Python
(`helpers.wkt_envelope`), not with ST_GeomFromText, for the same reason.

## Architecture: tile sets and WASM

`Map.export_tiles(name, dir)` copies a built (non-partitioned, all-local) source's parquet
pyramid to `dir` with `tileset.json` (format, version, storage encoding, the SourceLayout
with RELATIVE file names). `Map.add_tiles(name, dir_or_url)` reads it back as a
`TileSetSource` (sources/tileset.py): no original data, no build, no spatial. Why it works
without spatial: core DuckDB 1.5 reads GeoParquet's GEOMETRY and has `ST_AsWKB`; the
viewport prune is numeric; GeoJSON comes from shapely, registered as the DuckDB function
`mapso_wkb_to_geojson` (arrow UDF); stats are rescanned from the parquet (no ST_*);
polygon and click selections run on shapely too: a selection composes its geometry SQL
from the source's dialect (`selection_sql()` -> `map/selection_sql.py`: `SpatialSelectionSQL`
for a built source, `ShapelySelectionSQL` - arrow UDFs behind a numeric bbox prefilter -
for a tile set), and tests/test_tileset.py checks both return the same rows. What it
gives up: no render-time re-aggregation (stored bin x dimension rows are drawn as they are -
counts stay exact), and `render="mvt"` only where spatial exists
(it falls back to geojson in Pyodide). A URL tile set range-reads (see "URL tile sets
range-read" below), falling back to downloading each file whole into a temp dir.

WASM status (scripts/check_pyodide.py): `import mapso` and tile sets work in Pyodide
314.0.8; building does not (no `wasm_eh_pyodide` spatial). examples/08_earthquakes.py is
the demo (examples/15_wasm_tiles.py is a smaller one), exported by
scripts/export_wasm_demo.py: under `WASM` it micropip-installs mapso's wheel from
`public/` (its dependencies resolve normally), and `add_tiles` the tile set the export built instead of
`add_data`. Verified in headless Chromium: map, zoom, synced controls, crossfilter, and
viewport and click selections all run in the page.

**Static export (PMTiles, no Python).** `Map.export_pmtiles(name, path)`
(map/static_export.py) writes a source's vector tiles - the same `tile_mvt` the live map
serves - into one PMTiles file (optional `pmtiles` package, the `static` extra, imported
lazily; tiles gzipped, written in tile-id order). Which tiles: every z/x/y from min to max
zoom that a feature's bbox touches (SQL over full.parquet); tiles that encode empty are
skipped. The count is estimated first: over `max_tiles` (20k) an explicit `max_zoom`
raises, the default lowers itself to fit. Default `max_zoom` is the pyramid's top + 1 for
points (the first full-res zoom, which over-zooms exactly), top + 3 for lines/polygons
(grid quantisation), 10 with no pyramid. `filtered=True` (default) applies the active
server-side filters and records them in the metadata (`mapso.filters`).
`Map.export_html(names, dir)` writes `{name}.pmtiles` plus an index.html: MapLibre 5.3.1 +
pmtiles JS from unpkg, the layers' current specs (`layer.to_maplibre()`, no widget needed)
re-pointed at the pmtiles source, basemap, projection and `{{ col }}` tooltips; it passes
`layers=`/`columns=` to `tile_mvt` so tiles carry only what the page reads (earthquakes:
35 MB with every column, 5 MB with a short tooltip). The host must answer Range requests
(`scripts/serve_site.py` does; `python -m http.server` and `file://` don't). Asking GDAL's
MVT driver for a layer a tile doesn't have can segfault, so tests check layer presence by
name bytes. examples/16_static_embed.py, docs/user_guide/embedding.md.

**The docs landing page** (docs/index.md) links to the example's four pages rather than
embedding one: a crammed iframe of
the notebook read badly there. Its "Exportable to WebAssembly*" claim links to docs/roadmap.md,
a brief list of what COULD come next (WASM, larger than memory, data and layers,
integrations) - future work only, not a description of what works (that belongs in the
user guide; how_it_works.md has the memory limits): keep it current as items land. Under its centred title and tagline (no box, no
buttons; the "mapso" title's font is `--mapso-title-font` in extra.css, the headings' Lora for
now, and the header's site name uses it too) is the **example gallery**: a stack of
pictures, fanned out to both sides of the front one, with a panel naming it
(docs/javascripts/gallery.js). The stack keeps gallery.toml's order and does NOT wrap:
earlier examples sit on the left, later on the right (a wrapped stack put the last one
left of the first, which looked wrong). A picture behind, the arrows, arrow keys or a
swipe bring one to the front; clicking the front opens its link. It renders `docs/assets/gallery/gallery.json`, which
scripts/gallery.py writes from **docs/gallery.toml** (one `[[example]]` each: notebook,
title, blurb, link, `bounds`), and the pictures beside it, `{id}-light.jpg` and
`{id}-dark.jpg`, which it takes only when MISSING (delete them to retake): it `marimo
run`s the notebook (which serves the Studio view instead when there is one - the map is
found in any frame), pins the map over a 1500x1000 window, switches the page's
`dark`/`light` class (the basemap follows), `fitBounds` on the bounds through
`element.mapsoMap` (the widget leaves its MapLibre map there for scripts, js/src/index.js)
and shoots once every tile has loaded, cropping `CROP` (10%) off each side to 1200x800
(no controls or attribution in the picture). `pixel_ratio` (default 1.5) draws the map
that many times smaller in CSS pixels and denser: the gallery shrinks a picture to
~500 px, so small faint circles (08's radius-2 quakes) all but vanished at 1; 2 made
them too big. build_docs runs it (`uv run --with playwright`);
pictures and gallery.json are committed, and tests/test_docs_assets.py checks the JSON
is current. Every example notebook has a "View bounds" cell after its map
(`Map.view_bounds`, `(west, south, east, north)` rounded to 4 decimals) to copy from.

**The docs site carries the demos** (scripts/build_docs.py, deployed to GitHub Pages by
.github/workflows/docs.yml). `export_wasm_demo.py: DEMOS` registers each demo: a notebook,
a `prepare(public_dir)` that builds its tile sets, and optionally a marimo-studio view.
Each is exported twice into gitignored folders Zensical copies through as static files:
- `marimo export html-wasm --mode run --show-code` -> `docs/demos/{name}/`: the notebook
  on a page of its own, code shown read-only, linked from the dashboard's description
  ("notebook"). Run mode because edit mode's editor costs ~400 MB more of tab memory. An
  editable copy (`--mode edit`) goes to `docs/demos/{name}/edit/`, linked by a line the export
  writes under the title of the run copy's `intro(mo)` cell (`with_edit_link`, on a copy
  staged in `run/`: marimo's Pyodide kernel always reports `mo.app_meta().mode == "edit"`,
  so a cell can't tell the two pages apart; an injected floating button covered marimo's
  loading spinner); its `PUBLIC_URL` is set to the run page's `public/` (`html_url`), so
  it carries no second copy of the tile sets. The export writes marimo's DEFAULT config
  into the page, whose `auto_instantiate` is false, and edit mode obeys it (nothing runs
  until the reader presses run), so `run_on_open` flips it in the edit copy's index.html.
  The export's `CLAUDE.md` (marimo's assistant prompt) is deleted.
- `marimo-studio view export --runtime wasm` -> `docs/studio/{name}/`, shown FULL SCREEN
  by its page under `docs/examples/` (`earthquakes.md`): an iframe filling the window under the docs' sticky header and
  tabs (`navigation.tabs.sticky`; extra.css `.mapso-fullscreen` hides the page's title,
  sidebars, footer and padding, and sizes it `100dvh - 4.8rem`, `- 2.4rem` below 76.25em
  where the tabs hide). Links out of a view need `target="_top"` (or Studio's link router
  takes them); the view hides its "back to docs" link and its own theme toggle when framed (the
docs' header switches the theme). Each iframe boots its
  own Pyodide, so one demo per page.
- **The Examples tab** (zensical.toml nav): `examples/index.md` (cards, by topic), then
  one nav SECTION per example topic (California earthquakes: dashboard, marimo
  notebook, Jupyter notebook, Shiny app - each a full-screen iframe page under
  docs/examples/earthquakes/; Vessel trajectories: dashboard and marimo notebook, under
  docs/examples/vessels/), then the notebooks list.
- **Vessel trajectories reads its data from ANOTHER repository**, not the site: a public git
  repo (`abrichardson00/mapso-example-data`, cloned next to this one, folder `ais/`)
  holding what its `ais/build.py` writes (it imports mapso and examples/example_data.py
  from the sibling checkout, or MAPSO_REPO) - the `recent/` tile set (every vessel's last
  2 hours of trajectory that moved: ~128k 5-minute pieces, cut straight from the positions by
  `ais_tracks_sql(..., piece="5 minutes")`, with their `minutes` since the window's start
  and `vessel_group`, z4-z7 + full, ~27 MB; both are dimensions: `minutes` so each tile
  keeps the fade's steps apart, `vessel_group` (10 values) so the notebook's vessel type
  filter is exact at every zoom (~12% more, 23.9 -> 26.8 MB, all in the coarse tiles).
  It was 12 hours in hourly pieces: a 12-step fade, and a vessel's silences over 12
  hours left many trajectories starting mid-fade),
  `vessels.parquet` (one row per vessel, sorted by mmsi in 2048-row groups) and five days of
  trajectories in `trajectories/trajectories_{0-4}.parquet`: split BY VESSEL (consecutive mmsi ranges),
  sorted by mmsi, 2048-row groups, ~15 MB each. Split by day, the 10 vessels a selection
  loads cost 2.5x the requests and bytes (each vessel in five places), and a
  `PARTITION_BY` COPY lost the ORDER BY (each file is written by its own ordered COPY).
  scripts/check_vessel_trajectories.py prints the range-read MB per step (a click on 10
  vessels ~4 MB), plus `activity.parquet` (vessels broadcasting per hour, 120 rows: the
  time histogram's bars, which in the browser would cost a column read across every row
  group of the trajectory files). The notebook
  reads `https://raw.githubusercontent.com/.../ais` (MAPSO_AIS_DATA overrides it) natively
  and in WASM alike: raw.githubusercontent.com answers Range requests with
  `Access-Control-Allow-Origin: *`. Keep files under GitHub's 50 MB warning and out of
  LFS (raw serves an LFS pointer, not the file). Its DEMOS entry builds nothing;
  scripts/check_vessel_trajectories.py rewrites the page's data URL (it is in index.html
  twice: as text and URL-encoded) to the sibling checkout's `ais/`, so it checks a build
  before a push. Rebuild and push the data when the tile set format or the build changes. The hover menu lists topics, each
  with a fly-out submenu of its pages (tab-menus.js `menuOf`, one level deep).
  `docs/javascripts/tab-menus.js` builds the
  menu from the nav tree every page carries (the mobile drawer), re-run on `document$`
  after each instant navigation, for the tabs named in `MENU_TABS`. Zensical's templates
  are compiled into its binary, hence a script rather than a template override; the tab
  bar's `overflow` is set visible in extra.css or the menu is clipped.

**Studio's WASM runtime breaks `mo.notebook_location()`** (marimo-studio 0.4.1): the notebook
runs in a worker started from a `data:` URL, so notebook_location() IS that data: URL and
public/ can't be reached relative to it (micropip: "Cannot download from a non-remote
location"). Studio does copy public/ into the export. Workaround: the notebook has a
`PUBLIC_URL = None` line, which `export_studio_view` rewrites to the absolute URL the view
is served at - so the build must know it: `--base-url`, default zensical.toml's
`site_url`; `--serve` builds for localhost. The worker's origin is opaque, so even that
same-site fetch is cross-origin: the host must send `Access-Control-Allow-Origin` -
GitHub Pages sends `*`, `scripts/serve_site.py` does too, `zensical serve` and
`python -m http.server` do NOT (a blank-ish view whose cells say "Ancestor raised").

**One theme** (`docs/stylesheets/tokens.css`, `--brand-*` variables, light + dark). Its
values ARE Zensical's default palette (default/slate) plus a teal accent, so the docs
only map the accent onto `--md-primary-*`/`--md-accent-*` (extra.css) and keep the
default theme; fonts are marimo's own - PT Sans text, Lora headings, Fira Mono code
(`--brand-font-text/-heading/-code`; zensical.toml `theme.font` loads the text and code
ones, extra.css `@import`s Lora). A Studio view keeps a copy as `src/tokens.css`
(build_docs refreshes it, tests/test_docs_assets.py checks it - Studio's bundler can't
import outside the view, nor follow a remote `@import`, so fonts are a `<link>` in the
view's index.html) and maps it onto marimo's tokens (`html:root { --background ... }`,
to outrank marimo's `:root`); the html-wasm notebook page is NOT themed (marimo's own
light theme: injecting the docs' tokens and light/dark follower broke marimo's edit-mode
CSS); mapso's controls take `--mapso-control-accent`. Light/dark: Zensical
stores the choice in localStorage under `{site root path}.__palette` as `{index, color:
{scheme}}` - same origin, so a Studio view (src/lib/theme.ts) reads it, sets
marimo's `.dark` class + `color-scheme`, and follows the `storage` event; its toggle
writes it back (index 0 light, 1 dark: keep zensical.toml's palette order). The basemap
does not follow (it's chosen in Python).

**URL tile sets range-read; tiles are Hilbert-ordered.** `TileSetSource` reads a URL tile
set with HTTP range requests, so a viewport fetches the parquet footer and the row groups
its bbox overlaps, never a whole file: natively through DuckDB's httpfs
(`remote.ensure_remote_extension`), in Pyodide through `map/range_fs.py` - an fsspec
filesystem doing synchronous-XHR range requests, `con.register_filesystem`ed, URLs
rewritten to `mapsorange://{scheme}/{host}/{path}`, with a shared 64 MB LRU of 128 KB
blocks so a re-render costs no requests. That needs `fsspec`, a dependency of mapso in Pyodide only
(`sys_platform == 'emscripten'`; the marimo WASM notebooks install with deps=False, so
they still name it). Without it, if httpfs can't load, or if
the first read fails, the source falls back to downloading each file whole
(`_remote_mode` says which path is in use). `range_fs.py` imports nothing from mapso, so
`scripts/check_pyodide_range_reads.py` execs its source in a bare Pyodide.
The build writes every tile file in Hilbert order of the bbox centre (`ST_Hilbert` over
the file's own extent) in `config.PARQUET_ROW_GROUP_SIZE` (10k) row groups, instead of
`ORDER BY lat, lon`, whose row groups were latitude bands spanning the whole width
(BUILD_FORMAT_VERSION 4). Both matter: on Benelux roads z12 an Amsterdam viewport fetched
26 MB before, 19 MB with Hilbert alone, 7.6 MB with Hilbert + 10k groups (cost: a ~0.6 MB
footer, ~1.5% larger files). Ties in a click selection's distance now come back in scan
order. Tests serving tile sets over HTTP run the server as a subprocess
(`tests/range_server.py`): DuckDB holds the GIL while binding a query, so an in-process
server thread deadlocks httpfs.

## Architecture: synced controls

`Map.controls()` (mixins/controls.py) returns one synced widget per filter, keyed by
`(source, column)`: a `RangeControl` (histogram + x brush) for a `RangeFilter`, a
`CategoryControl` (clickable value list) for a `MultiSelectFilter`. `synced_select` is a
one-of-many choice with the same mechanics for things that are not map filters (08's
selection mode), and `synced_range(x, counts, width=)` a RangeControl over bars you
supply (`SyncedRange.value` is `(lo, hi)` in x's units, datetimes on a time axis;
`set_bars` redraws them under the brush; `snap=True` sets the control's `snap` trait to
the bin width, and the JS snaps the brush's edges to it while dragging - a new brush
widens out to whole bins, a moved edge rounds; 17's time window). A range control's axis has
round ticks between its end labels (js/src/controls.js `axisTicks`: UTC-aligned
hours/days/months/years, 1-2-5 numbers, ~60 px apart; a label that would collide with
an end label, a neighbour or the no-brush hint is dropped). They exist because of a marimo fact:

- **marimo keeps an input element's value in the browser that set it.** The kernel
  receives it and stores it (`session_view.ui_values`), but only replays it to a view that
  (re)connects - it never sends it to the OTHER open views. An `mo.ui.altair_chart` brush
  filtered the map everywhere, but a second tab or a marimo-studio view never showed the
  brush. Swapping in another marimo element cannot help. Rule: anything that must look
  the same in every view has to come from state the kernel owns and pushes.

So the controls are built like `MapWidget`:
- **The map is the single state store.** A control is a VIEW of `map.filters[source][name]`,
  never the owner of a value (`map/controls.py`: `RangeBinding`, `CategoryBinding`). A
  view's write becomes `_update_filter_property(...)`; the control starts from the
  filter's current state, so re-creating it or mounting a new view shows the brush that
  is applied. A fresh filter keeps every row, so a fresh control has no brush / all
  selected, which `Filter.is_noop()` leaves out of the render SQL - displaying a control
  never triggers the raw full-res fallback.
- **Every change is re-sent to EVERY view** (`widget/controls.py: SyncedControl`). A
  view's write arrives under ipywidgets' property lock, which suppresses the echo, and
  marimo drops the `echo_update` it would send anyway - exactly why the other views never
  heard. The control calls `send_state(trait)` itself after applying a view's write; the
  JS ignores an update equal to what it already shows, so the round trip ends there.
- **Wire units**: numbers as-is, timestamps as epoch ms (naive = UTC). Back in Python the
  value takes the type of the column's min (`from_wire`): dates for a DATE column, so the
  filter's bounds stay comparable with the column and `is_noop` keeps working. A brush at
  the domain edge snaps to the column's exact min/max objects (a full-width brush is
  provably a no-op).
- **Crossfilter** (`map.crossfilter`, default True): after each view update and filter
  change every control re-counts its bins for the viewport and the OTHER filters on its
  source (`_crossfilter_read`: the zoom-matched tile, bbox-pruned, with the render's
  time-bucket widening/weighting, `exclude=` on the filter-SQL builders) and pushes them
  as its `current` trait. While the viewport holds at most
  `config.CROSSFILTER_FULL_RES_MAX_ROWS` (250k) features - counted from the tile's
  n_geoms_aggregated, exact and cheap - it reads the RAW rows instead: a tile's counts
  are exact in total but not per bin (bucket starts spread over bins, a measure's
  per-group mean), so with everything in view every bar looked short of its total. Raw
  time counts are binned on the scanned histogram's own grid (`_time_grid`: its first
  and last bars are the data's true min/max; the column's min can be coarser). Exact for dimensions and at full resolution; a measure on an
  aggregated tile is binned by its per-bin mean (the render's estimate). The JS matches
  current bins to the scanned histogram by bin INDEX, not x (float rounding). A time
  dimension read from a TILE holds bucket starts: each bucket's count is spread over the
  bins it overlaps (`RangeBinding._bucket_spread_sql`), or every count piled into the
  bucket's first bin - a comb under the brush. A source with a `selection_mode_control`
  is counted over THAT selection instead of the viewport (`_crossfilter_scope`): the
  drawn polygons or the click's pick radius, at full resolution, as a geometry predicate
  in the source's selection dialect (spatial, or shapely for a tile set) over
  `geom_read_expr`, behind the selection's bbox - the same rows `get_selection` returns.
  Re-counted on a mode change, a draw/edit/delete and a click (`_handle_update`); an empty
  selection (no polygon yet) counts 0.
- **Static category counts** (a CategoryControl's bars before crossfilter, `static=True`):
  for a column that is a tile dimension they are read from the COARSEST tile, where a
  dimension's per-value counts are exact (it is a group key) and which the first render
  has already read; other columns count full resolution. Counting a remote full
  resolution cost a whole extra file in Pyodide (range_fs reads 128 KB blocks, wider than
  a small file's column chunks).
- **Per-value bars**: a numeric/timestamp column with at most `HISTOGRAM_BINS` (100)
  distinct values is scanned as one bar per value (`histogram_per_value`, stats.py), like
  a partition column; 24 hourly values in 101 even bins drew a comb too. The control then
  groups the crossfilter by value, and the JS counts a bar inside the brush only when its
  VALUE is (`bins.per_value`), as the filter does.
- **Histogram time zone**: timestamp bins are built with `make_timestamp(epoch_us)`, not
  `to_timestamp()` (a TIMESTAMPTZ, which a cast back to TIMESTAMP moved into the session's
  zone - bins hours away from the column's min/max).
- **marimo binds a widget's comm, and the virtual file serving its ESM, to the cell that
  CREATED the widget** (`CommLifecycleItem`, `VirtualFileLifecycleItem`) and disposes
  both when that cell re-runs: a ModelClose to every view, the JS unserved. A control is
  created by whichever cell first calls `m.controls()` - usually one that references `m`
  and so re-runs on every pan - while the widget lives on, held by the map. Every view
  then reported "Model not found" after the first map move. `ui/marimo/filter_options.py:
  bind_widget_to_cell` moves those two lifecycle items to the MAP's cell
  (`MarimoMap._home_cell_id`), so they are disposed when the map is rebuilt, like the map
  widget's own; `ensure_widget_open` re-opens a comm under the same model id if one gets
  closed anyway. This reaches into marimo's `cell_lifecycle_registry` (no public API
  hands a resource to another cell) - re-check it when marimo is upgraded.
- **Reactivity in marimo**: the wrapped elements are `mo.ui.anywidget`s (`SyncedElement`,
  `.value` = the control's value), so a cell that references one re-runs on a change from
  ANY view. `m.filters_changed` (a `mo.state` getter, also returned by
  `filter_controls`/`filter_options`) is for cells that reference only the map - bound to
  a GLOBAL name (`filters_changed = m.filters_changed`), since marimo tracks state by the
  names a cell references: `m.filters_changed()` inside the cell never re-runs it
  (verified in examples/15_wasm_tiles.py). The flip side: a cell naming `m` at all re-runs
  on every pan (the map's value is its whole widget state). Work that should follow only
  a selection reads `m.selection_state(...)` (also bound to a global name) and writes
  through `add_dynamic_data`'s handles and `con = m.duckdb_con`, keeping `m` out of the
  cell; likewise a bound method (`set_bars = window.set_bars`) lets a cell update an
  element without re-running when it changes. A widget
  is wrapped exactly once (`synced_element` caches on the map): two elements sharing one
  comm would only re-run the last one's cells.
- **Browser verification**: `scripts/check_synced_controls.py` drives the notebook and the
  Studio view of 08 (served at `/` and `/dashboard/` of a headless `marimo edit`) in two
  Playwright pages and asserts the brush, the select and the kernel's counts in both
  directions, plus a late-mounting view. Kill a server with `fuser -k <port>/tcp`, not
  `pkill -f` (which can kill your own shell).

## Architecture: layer styling and tooltips

- **`Map.update_layer(layer_name, **args)`** restyles a layer that is already on the map.
  It takes the `add_*_layer` arguments plus `visible`. `map/layer_style.py` is the single
  table of which argument sets which property per layer type (`size` is a circle's radius
  but a text layer's font size). It validates every argument before it changes anything.
  The property setters default to the `KEEP` sentinel (layers/layer.py), so `by=None`
  CLEARS a graded property (`size_by=None`). A None value still means "keep".
  `opacity_by` (circle, line, fill, text: MapLibre can't grade a heatmap's or an
  extrusion's opacity) fades a layer by a numeric column, from `Layer.OPACITY_FLOOR`
  (0.1) x opacity at the column's min to opacity at its max, easing in (an exponential
  interpolation whose base is scaled to the column's range so halfway is
  `OPACITY_FADE_MIDPOINT`, 0.25, of the way up: a linear fade looked nearly solid, the
  upper half of the range all reading as opaque); 17 fades each vessel's 2
  hours by `minutes`, so a trajectory shows its direction. Vector tiles can't carry a
  per-vertex `line-gradient` (it needs a GeoJSON source with lineMetrics), so a fade is
  as fine as the pieces it is drawn in (17: 5 minutes). The layer control has it as a
  "faded by" column under Opacity (state `opacity_by`/`opacity_by_options`, absent for
  heatmaps and extrusions).
- **A colormap is a pypalettes NAME or a BLEND**: a list of two or more colours,
  interpolated in order (`colormap=["#00796b", "orange"]`, stored as hex).
  `helpers.resolve_cmap` is the one place either becomes a colormap (`map/colors.py`,
  from pypalettes' `load_palette` hex list: its `load_cmap` imports matplotlib); every
  layer type (heatmap included) and the control's swatches go through it. A layer
  remembers its last palette, blend, solid colour and graded column (`_last_*`), and
  `layer_state` reports them (`palette`, `blend`, `solid`, `last_by`) so a control
  switching between kinds of colouring comes back to what was there. A first blend is
  the two ends of the layer's palette.
- **`Map.layer_control()`** is a `LayerControl` (widget/controls.py), built like the
  filter controls: the map's layers ARE its state (`layers` trait,
  `layer_style.layers_state`). A view never writes the trait itself. It sends
  `{"type": "edit", layer, changes}`, the map applies the changes through `update_layer`
  and sets the trait, and that reaches every view. A refused edit re-sends the state, so
  the view snaps back. The JS updates inputs in place and skips the one the user is
  working (a dragged slider, an open colour picker). It rebuilds the DOM only when the
  shape changes. Colour is a one-line trigger that opens a POPOVER (the Popover API's
  top layer, `popover="manual"` with its own outside-click/Escape dismissal - "auto"
  light-dismiss would fight the native colour picker): Single / Blend / Palette, the
  graded column, and swatches - the host's accent first (`--mapso-accent`), then any
  colours the host lists in `--mapso-control-swatches`, then fixed map-safe defaults.
  The top layer escapes overflow-hidden/scrolling ancestors, so it overlays instead of
  resizing the card. `layout` (trait and `layer_control(layout=)`): "dropdown" (default)
  puts a layer picker above ONE layer's card - every card is built, the others are
  `hidden`, and which layer is picked is each view's own (like an open accordion), so it
  is not synced; "list" stacks every card; one layer shows no picker.
  `MarimoMap.layer_control()` / `ui.marimo.layer_options()` wrap it once
  as a `SyncedElement`. The old marimo dropdown/slider/table version is gone (its values
  stayed in one browser).
- **Layer type switching** (`Map.set_layer_type(name, type)`): `Map._layer_variants`
  keeps one Layer object per type under a name. Switching back restores that object, so
  its style comes back. A new type starts from the old one's colour and opacity
  (`layer_style.carry_style`). The widget swaps the MapLibre layer in place:
  `MapWidget.remove_layer` returns the id above it, the replacement is added with that
  `before_id` under the same id, and the tooltip is re-set or removed (a heatmap has
  none). Client-side filters are re-applied, and a GeoJSON source's data is re-pushed.
  The JS binds tooltip handlers once per layer id and reads the current template, so a
  replaced layer needs no rebinding. The control offers `layer_style.layer_types_for`
  (types that draw something for the source's geometry families).
- **Basemap follows the page** (`theme="auto"`, MarimoMap's default, or a `(light, dark)`
  pair): the widget's `basemaps` trait holds both style URLs. Each VIEW reads its own
  page's scheme (js/src/index.js `pageScheme`: a `dark`/`light` class, Zensical's
  `data-md-color-scheme`, JupyterLab's `data-jp-theme-light`, `data-theme`,
  `color-scheme`, the OS - `<html>` before `<body>`: marimo leaves a load-time `dark`
  class on `<body>` while a Studio view toggles `<html>`). It watches the scheme with a MutationObserver and swaps with
  `setStyle(url, {transformStyle})`, carrying over every source and layer that was not
  the old basemap's (mapso's and mapbox-gl-draw's). The basemap's own ids are recorded
  at load, before anything of ours is added. Ops are held while the new style loads, and
  the projection is re-applied after it. This replaced MarimoMap's
  `mo.app_meta().theme`, which was fixed when the map was made.
- **Jupyter** (`ui/jupyter/map.py`): `JupyterMap` creates its widget in `__init__` like
  `MarimoMap` (`add_layer` pushes live, `show()` is always `self.m`, a bare `m` displays,
  `theme="auto"`). Nothing re-runs on its own in Jupyter, so it adds callbacks:
  `on_selection(source, fn, mode)` calls `fn(get_selection(...))` only when the
  selection's key changes (bounds/zoom, drawn polygons, click point, a filter-change
  counter), and `selection_output(...)` is a self-refreshing `ipywidgets.Output` cached per
  arguments so a re-run cell doesn't stack callbacks. `layout()` puts the map and its
  controls in an `HBox`. JupyterLab must see anywidget's and jupyterlab_widgets'
  labextensions from the project environment (the `jupyter` extra): a
  `uv run --with jupyterlab` server renders widgets as text ("Exception opening new
  comm") unless `JUPYTER_PATH=.venv/share/jupyter`. `scripts/check_jupyter.py` drives
  `examples/jupyter/earthquakes.ipynb` in a real JupyterLab. Finishing a polygon with a
  double-click also fires a map click, so a check must wait for its own click's point.
  VS Code / Colab are untested.
- **Shiny** (`ui/shiny/`, via shinywidgets): `ShinyMap(Map)` builds its MapWidget at
  construction (`m.widget`, returned from `@render_widget`) and turns
  `on_update`/`on_filter_change` into `reactive.value` counters. `m.selection(source,
  mode)` and `m.selection_calc(...)` re-run on map interactions, filter changes and the
  mode control (`reactive_read`). MapWidget and the synced controls work unchanged over
  shinywidgets' comm: custom messages go through a Shiny input handled in a reactive
  effect, replies are sent on flush. Tile buffers travel as base64 in the websocket JSON
  (~33% overhead) and arrive in JS as DataViews. shinywidgets refuses widgets built
  outside a session, so build the map and the controls in the server function, never in
  a `@render_widget` (closed when it re-runs); importing shinywidgets in a test process
  breaks widget construction there, so tests/test_shiny.py never does. `Map.widget` is an
  instance attribute, so a subclass can't make it a property. scripts/check_shiny.py
  checks it in the browser (it wraps `window.WebSocket` in an init script: Playwright's
  `page.on("websocket")` saw nothing).
- **shinylive** (scripts/export_shinylive.py, run by build_docs into docs/shinylive/,
  page docs/examples/shiny.md): examples/shiny/app.py runs in shinylive's Pyodide (its
  0.11 assets: Python 3.14, DuckDB 1.5.1, shinywidgets 1.0, anywidget 0.11) with no
  change to ShinyMap. Under `sys.platform == "emscripten"` the app `add_tiles` a tile set
  the export builds into `earthquakes/tiles/quakes/`, resolved against the worker's URL
  (`{site}/shinylive/pyodide-worker.js`), and range-reads it. mapso's SOURCE is copied
  into the app folder (not on PyPI yet; requirements.txt can't name a wheel by relative
  URL; its wheel pins anywidget 0.9 where shinylive ships 0.11), so requirements.txt
  lists mapso's runtime deps itself - keep it in step with pyproject. maplibre and
  pypalettes come from PyPI at page load, so the page needs pypi.org. (A reader once
  hit "Can't fetch metadata for 'maplibre'", probably on a network blocking PyPI; for a
  while the export vendored maplibre/pypalettes and the checks refused PyPI. Undone
  deliberately: the readers this site is for can reach PyPI, as every marimo WASM demo
  already assumed.) requirements.txt must also name maplibre's deps that shinylive's
  Pyodide has (anywidget, branca, jinja2, pydantic): the export copies only the Pyodide
  wheels it sees a need for, and an uncopied one 404s ("preload error ... branca").
  The app renders in an iframe shinylive makes, so a check must find its frame. In a
  sandbox where headless Chromium has no network, `check_shinylive.py --proxy` fetches
  through Playwright (`PW_EXPERIMENTAL_SERVICE_WORKER_NETWORK_EVENTS=1`, since the
  service worker makes some requests; wait with `page.wait_for_timeout`, not `sleep`, or
  the sync API never runs the route handlers).
- **JupyterLite** (scripts/export_jupyterlite.py, run by build_docs into
  docs/jupyterlite/, page docs/examples/earthquakes/jupyter.md): the SAME notebook as
  native Jupyter, with a `WASM = sys.platform == "emscripten"` branch (piplite installs,
  then `add_tiles` from `{site}/tiles/quakes`, found by splitting the kernel worker's
  `js.location` at `/extensions/`). jupyterlite-pyodide-kernel 0.8.8 = Pyodide 314.0.8,
  the version mapso's WASM support is verified on. The site ships only mapso's wheel
  (`--piplite-wheels`; drop it once mapso is on PyPI) and the notebook runs
  `piplite.install("mapso")`: dependencies resolve normally (fsspec is a dependency of
  mapso under `sys_platform == 'emscripten'` only, for range_fs.py), Pyodide's
  builds for compiled packages and PyPI for the rest (comm, which the kernel installs
  at startup, also comes from PyPI). With piplite's `disablePyPIFallback` all of those
  would have to be bundled instead - that was tried and undone (see Shiny above). The
  build's frontend anywidget extension is uv.lock's version, which is mapso's pin, so it
  matches the anywidget the kernel installs.
  The single-notebook UI (`notebooks/`) has no `window.jupyterapp`: a check runs cells
  through the Run menu.
- **Theming without Python**: unset, the tooltip and controls read the HOST's tokens -
  marimo's `--popover`/`--popover-foreground`/`--primary`/`--border`/`--radius`/
  `--text-font`, then JupyterLab's `--jp-*`, then fixed defaults (js/src/widget.css,
  controls.css). In a marimo-studio cell marimo's tokens are re-declared on the cell's
  root from Studio's `--marimo-cell-*` variables (else transparent/Canvas/CanvasText),
  so a view themes mapso through those; marimo tokens set on the view's `:root` never
  reach a cell. Inside marimo's widget output (a notebook, the html-wasm demo) the
  `.marimo` root holds marimo's DEFAULT tokens, not the page's, so the docs' tokens.css
  sets the `--mapso-*` variables directly - they inherit through everything.
- **Map height from the host**: the widget's height is `var(--mapso-map-height, <Map
  height>)`, so a view sizes the map in its own CSS (08: `.explorer`). A range
  control's plot does the same with `--mapso-range-height` (px; else its `height`
  trait). It is CSS, not a
  measurement of the host, on purpose: filling a host whose height comes from its content
  (other output in the same cell) would grow without end.
- **Tooltip theme**: the popup has the class `mapso-tooltip`. js/src/widget.css styles it
  entirely through `--mapso-tooltip-*` variables, and the default template is a
  `table.mapso-tt`. `Map(tooltip_style=dict|str)` becomes the widget's synced
  `tooltip_css` trait (`widget.tooltip_css()`): a dict sets the variables, a string is raw
  CSS. The JS nests it under `.mapso-map[data-mapso-view=...]` (CSS nesting), so it is
  scoped to one map. Example 08 passes `var(--brand-*, fallback)` values. Custom
  properties inherit into marimo's shadow root, so the tooltip follows the docs'
  light/dark scheme.

## Gotchas / constraints

- **Parquet is always written to real files, never in-memory** — except with
  `parquet_url=`, where nothing is written at all (the source reads its tiles from the
  remote location; see **Remote tiles** above). Otherwise: by default a throwaway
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
- **Default palettes must stay clear of white and black.** `map/config.py: COLORMAPS`
  (the layer-options UI's choices, the first one the default) are pypalettes names whose
  every colour has CIELAB L* within `COLORMAP_LIGHTNESS_RANGE` (25-85), checked by
  `helpers.colormap_is_map_safe` and enforced by tests/test_colormaps.py: a class drawn
  near-black vanishes on the default dark-matter basemap, near-white on positron (the
  old "Amethyst" ended in #000000, "Sunset" in cream). An explicit `colormap=` that fails
  is honoured but logged. A feature with no value in the colour-by column (a NULL
  height, an unseen category) draws in `MISSING_VALUE_COLOR` (mid grey): MapLibre's own
  fallback for a colour expression that yields nothing is black.
- **add_layer / add_filter are idempotent** (so re-running a notebook cell is safe): the
  dict key is the identity and re-adding an existing key is a no-op that returns the
  existing object — no `_2`/`_3` suffixes. `add_filter`: one filter per (source, column,
  filter type), named `{source}_{col}_{filter_type}`; pass an explicit `filter_name` for a
  different slot. `add_layer`: one layer per name, auto-named
  `{source}_{layer_type}_layer`; to stack several same-type layers give each an explicit
  `layer_name`. MarimoMap also skips the maplibre widget push on a no-op re-add.
- **The input no longer has to be a frame in RAM, but the BASE TABLE still is.** A file,
  URL, query or relation is read straight into DuckDB (see **Architecture: inputs**), so
  nothing is materialised in Python (an ibis table on a foreign backend is the exception —
  it arrives as Arrow) — but step 1 of the build is still
  `CREATE TABLE ... AS SELECT`, in an in-memory connection. So the ceiling moved, it did
  not disappear. Two mitigations: (1) a guard with TWO limits (`inputs/guard.py`, all SQL
  over the input relation), both raising unless `override_big_data_warning=True` —
  `max_input_gb=2.0` guards the BUILD: an estimate from the Arrow footprint of a sample
  scaled by `COUNT(*)`; with `partitions=` the LARGEST partition is what's measured (a
  `GROUP BY` on the partition keys), and the error suggests partition columns from a light
  scan (`mapso/map/partitions.py: suggest_partition_columns`).
  `max_input_vertices=5_000_000` (`config.MAX_INPUT_VERTICES`) guards the BROWSER:
  line/polygon vertices drive the size of the GeoJSON pushed on load (the whole dataset is
  rendered at coarsest zoom — the AIS 50k-row example is only 73 MB but 3.1M vertices →
  48 MB of JSON → browser OOM). Counted with `SUM(ST_NPoints)` on a reservoir sample and
  scaled (it used to be a regex over WKT text in polars). POINT/MULTIPOINT rows don't
  count (point renders are bounded by binning + the full-res row cap), and the whole input
  is measured even when partitioned (partitioning shrinks build memory, not the rendered
  payload). (2) `partitions=` bounds the build's peak memory to the largest partition + its
  cascade (the full base table still exists briefly for the global scan/classification).
  The DuckDB connection (`spatial_duckdb_connect`, helpers.py) is in-memory, with
  `memory_limit` set to `config.DUCKDB_MEMORY_LIMIT` (0.4) of the memory AVAILABLE at
  connect time (MemAvailable, capped by the process's cgroup), floored at 1 GiB, or
  `Map(memory_limit=0.7 | "24GB")` per map - not
  DuckDB's default of 80% of TOTAL RAM, which on a busy machine only spills once the
  machine is already out of memory (that took a WSL VM down on example 10). Past the
  limit DuckDB spills to its temp_directory (`.tmp` in the cwd for in-memory DBs). Memory
  OUTSIDE DuckDB's buffer manager is not capped by it: Python and the input frame, and
  GEOS-backed aggregate states (ST_Union_Agg) - see the cascade note below. True LTM from
  here means making the base table a view/scan rather than a table. (The cascade itself is fine — each level is smaller than the one below.) Spatial
  partitioning (e.g. geohash dirs for VIEWPORT pruning, as opposed to column partitioning
  which prunes on FILTERS) is a designed-for-later extension that composes with column
  partitions.
- **Prefer handing add_data a path or query over a dataframe** - the examples do. A
  dataframe is a second in-memory copy that DuckDB's memory_limit doesn't see. CSV paths
  get `max_line_size=config.CSV_MAX_LINE_SIZE` (16 MB) and `buffer_size` (32 MB) by
  default: WKT geometry lines exceed DuckDB's 2 MB default (a pipelines CSV had a 7.8 MB
  line), and without an explicit buffer_size DuckDB allocates 16x max_line_size PER READ.
  A raw `read_csv(...)` inside a query string is read as written, so pass both there too.
  Time buckets: `date_trunc` turns a DATE into a TIMESTAMP, so the cascade casts DATE
  buckets back - a column must keep ONE type across full.parquet and every tile.
- The `zooms` schema and all build tables are shared on ONE DuckDB connection per Map;
  `_cleanup_existing_tables` and `spatial_duckdb_connect` drop leftovers on re-add.
- **Never put ST_Union_Agg (or another GEOS-state aggregate) in a GROUP BY that point
  groups go through.** The cascade groups POINT rows in a separate branch with no union
  (`UNION ALL BY NAME` with the line/polygon branch; exact, since geom_family is a group
  key). Merely having the aggregate in the SELECT gives every group a union state, FILTERed
  rows included, allocated by GEOS outside DuckDB's buffer manager (memory_limit can't cap
  it, it can't spill): on example 10's 13M points it pushed the first zoom level past 8 GB;
  split, the whole build peaks at ~4.7 GB, and completes under a 5 GB cgroup by spilling.
- `SUM(INT)` is HUGEINT in DuckDB and the column scan chokes on it — measure sums are
  cast back to BIGINT (see `_group_measure_parts`).
- Timestamp dimensions are stored truncated in aggregated tiles, so range filters are
  widened to whole buckets on tiles (`render_filter_condition`) and counts are scaled by
  a sub-bucket overlap weight (`render_time_weight`); the full-res path keeps exact raw
  conditions. Don't break that split when touching filtering.
- `anywidget` and `maplibre[anywidget]` are pinned in pyproject, `duckdb` is capped `<2`
  (2.0 removed `relation.fetchone()`, used throughout - port before lifting it); use `uv`
  (not pip) for dependency changes so uv.lock stays consistent.
