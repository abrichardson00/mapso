# duckdb-tile-server

A Python map widget for rendering large geospatial datasets in notebooks. You hand it a
polars dataframe with a `geom` column; it renders it in a MapLibre map that stays fast at
every zoom, and lets you pull the data back out (as dataframes) based on what's on screen
or what you've drawn.

The name is aspirational: there is **no HTTP tile server yet**. The data path is
DuckDB → parquet on disk → GeoJSON pushed to a MapLibre widget over the anywidget comm.
(`fastapi`/`uvicorn` are declared dependencies for the future serving layer.)

## How it works

A `Map` holds **sources** (datasets), **layers** (rendering), and **filters**, and runs
spatial queries in an in-process DuckDB (spatial extension).

**Data pipeline.** On `add_data()`, the dataframe is loaded into in-memory DuckDB and a
**zoom pyramid** is built: at each pre-simplified zoom, features are grouped into
*spatial bin × low-cardinality dimension × geometry-family* cells ("cube-style"
aggregation) — points become count-weighted points, lines/polygons become simplified
unions. Each zoom level is then spilled to spatially-sorted **parquet** (in a temp dir)
and the in-memory tables are dropped. At render time, reads stream from parquet with
numeric-bbox row-group pruning. Storage backends: `storage="geoparquet"` (default, WKB
geometry) or `storage="parquet"` (GeoJSON text).

**Rendering.** On a view change, the map queries the appropriate parquet file for the
viewport and pushes a GeoJSON FeatureCollection to the widget. Two protections keep this
bounded: a per-viewport **feature budget** (75k — dense viewports step to coarser tiles)
and a **selective-filter fallback** (a filter matching ≤ 20k features in view renders the
real full-resolution features, so narrow filters stay exact at any zoom).

**Render cache (view-update hysteresis).** Two regimes, per source:

- *World*: while the render reads the coarsest (most aggregated) tile, the layer holds
  the whole-world dataset, set once. Returning to whole-world view re-pushes the cached
  GeoJSON with no query; it's rebuilt only when server-side filters change.
- *Dynamic* (any finer zoom): the layer holds a **buffered superset** of the viewport
  (`Map(render_buffer_fraction=0.2)`, per side). A refetch happens only when the viewport
  leaves that superset or the zoom moves more than `Map(zoom_hysteresis=1.0)` levels —
  small pans and zooms cost nothing.

**Selection.** Sources added with `selected_by=["bounds", "polygon"]` can be queried back
as **lazy DuckDB relations** (materialize with `.pl()`/`.df()`):
`get_data_in_bounds()`, `get_data_in_polygon(s)`, `get_data_in_selected_polygons()`,
`get_data_in_not_selected_polygons()`. Bounds selections track the exact current viewport;
polygon selections intersect the drawn polygon only, so they're stable as you pan/zoom.
`get_selection(source, mode)` is all of them behind one call (`"viewport"`, `"polygons"`,
`"click"` or `"auto"`), and `selection_mode_control(source)` a synced picker for the mode.
In marimo, a cell calling one of these re-runs automatically on every map interaction.

## Quickstart

**Marimo** (the map *is* a reactive UI element):

```python
from mapso.ui.marimo import MarimoMap

m = MarimoMap()
m.add_data("quakes", "quakes.csv", selected_by=["bounds", "polygon"])
m.add_circle_layer("quakes", color_by="depth", size_by="magnitude")
m.add_filter("quakes", "DateTime")          # adds a time-range filter
controls = m.controls()                     # one synced control per filter
# display: m, controls[("quakes", "DateTime")]   # in marimo cells
```

The controls (a brushable histogram, a category list) keep their state in the kernel, on
the map's filter: a brush in any view - the notebook, a second tab, a marimo-studio view -
moves the brush everywhere and filters the map, and a cell that references the control
re-runs. Outputs stay plain Python/SQL over the map (`m.get_data_in_bounds(...)`), so a
dashboard needs no linking code. See docs/user_guide/controls.md.

**Jupyter / anywhere anywidget runs** (framework-neutral core):

```python
from mapso.map import Map          # or mapso.ui.jupyter.JupyterMap

m = Map()
m.add_data("ports", "data/ports.parquet", selected_by=["polygon"])
m.add_circle_layer("ports", color_by="continent")
display(m.show())
# draw a polygon on the map, then:
df = m.get_data_in_selected_polygons("ports").pl()
```

Run the walkthroughs: `uv run marimo edit examples/04_points.py`. They cover points,
lines, polygons, heatmaps and multi-layer maps over public data, from 12k ports up to
4.2M Overture road segments, 8.8M AIS positions and 13M population cells, each with a
filter and a viewport / polygon / click query. See `examples/README.md`.

## Repository layout

```
src/mapso/
  map/
    map.py            Map core: sources + layers + filters + view state (mixins)
    mixins/           data (add_data/selection state), layer_api, filtering,
                      selection, interaction (view updates + render cache), widget
    sources/          ParquetSource (the unified source: cube pyramid, parquet spill,
                      budget walk, plan/build split) + GeoParquetSource + dynamic source
    layers/           circle, fill, fill-extrusion, line, heatmap, text
    filters/          multiselect, range (server-side or client-side)
    bundle.py         serialize a map to a parquet + manifest bundle
  simplification/     zoom plans: policies/ (DensityPolicy default, LegacyPolicy,
                      NoSimplification) + backends/ (compute engines that execute a plan)
  ui/marimo/          MarimoMap + synced filter and layer controls
  ui/jupyter/         JupyterMap (auto-refreshing selection output)
  synthetic.py        seeded synthetic datasets for tests/benchmarks
examples/             marimo notebooks (01–15) + example_data.py (their datasets)
tests/                pytest suite (run: uv run pytest)
docs/                 Zensical site (overview, user guide, WASM demos, API reference)
data/                 example datasets (small ones committed; data/large/ fetched)
TODO                  working backlog
```

## Commands

```bash
uv sync                 # install
uv run pytest           # test suite
uv run marimo edit examples/08_earthquakes.py
```

## Key knobs

- `add_data(name, df, selected_by=..., storage="geoparquet", dimensions=...,
  dimension_max_cardinality=50, parse_dates=..., simplification=...)` — column
  classification (dimensions = exact-filterable GROUP BY keys; measures = mean+sum;
  anything else = passthrough) is auto-detected by cardinality unless overridden.
- `Map(theme=..., render_buffer_fraction=0.2, zoom_hysteresis=1.0)` — render-cache
  tuning (see above).
- `ParquetSource.RENDER_FEATURE_BUDGET` / `FULL_RES_FALLBACK_MAX_ROWS` — the two
  dominant performance caps (parquet_source.py).
- `add_filter(source, col, filter_type=None, client_side=False)` — server-side filters
  re-fetch re-aggregated data (correct at every zoom); client-side ones are instant
  MapLibre filters (full-resolution zooms only).

## Potential TODOs

- **World layer via visibility toggle** (alternative to the current world-GeoJSON
  cache). Instead of re-pushing the cached whole-world GeoJSON when the map returns to
  whole-world view, hold the world dataset in its *own* maplibre source with a parallel
  set of "world" layers, and flip `visibility` on regime change. That would make the
  world dataset truly set-once (zero data transfer even on crossings, and trivially
  cheap once an HTTP tile server exists), at the cost of a duplicated layer stack:
  paint-property updates, tooltips, client-side filters and the centroid source variant
  would all have to be applied to both stacks. Only worth it if profiling shows the
  crossing re-push (a small, infrequent message) is a bottleneck.
- See `TODO` for the wider backlog (HTTP tile server, vector-tile-URL sources, temporal
  slider, per-layer visibility, request queueing/cancellation, ...).
