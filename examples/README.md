# Examples

Runnable marimo notebooks. The project installs editable (`uv sync`), so imports resolve
with no `PYTHONPATH`:

```bash
uv sync                                    # once (installs the package editable)
uv run marimo edit examples/01_quickstart.py
```

Most notebooks follow the same shape: a map, a **filter** applied to it (mapso's synced
controls next to the map), and a **query back out of the map** below it: what is in the
viewport (`get_data_in_bounds`), inside a drawn polygon (`get_data_in_polygons`) or under
a click (`get_clicked_data`), as a lazy DuckDB relation that re-runs on every pan, zoom,
draw and filter change.

## Data

Every dataset is public. `example_data.py` knows where each comes from and how to turn
it into GeoParquet; a notebook calls `dataset("roads")` and gets a local path, built on
first use.

| dataset       | rows   | geometry | source                                    | file                               |
|---------------|--------|----------|-------------------------------------------|------------------------------------|
| `ports`       | 12k    | point    | UN/LOCODE (UNECE)                         | `data/ports.parquet` (committed)   |
| `countries`   | 177    | polygon  | Natural Earth 1:110m                      | `data/countries.parquet` (committed) |
| `earthquakes` | 64k    | point    | USGS ComCat, California M2.5+ since 1990  | `data/california_earthquakes.parquet` (committed) |
| `roads`       | 4.2M   | line     | Overture Maps transportation, Benelux     | `data/large/` (~450 MB, fetched)   |
| `land_use`    | 1.4M   | polygon  | Overture Maps base/land_use, Benelux      | `data/large/` (~350 MB, fetched)   |
| `ais`         | 8.8M   | point    | NOAA/BOEM Marine Cadastre AIS, 2023-06-01 | `data/large/` (~120 MB, fetched)   |
| `ais_tracks`  | 344k   | line     | the same day as hourly vessel tracks      | `data/large/` (~50 MB, built)      |
| `population`  | 13.3M  | point    | Meta Data for Good (HDX), Australia       | `data/large/` (~45 MB, fetched)    |

Prefetch them all before a demo (downloads ~1 GB, a few minutes):

```bash
uv run python examples/example_data.py          # list them, and which are present
uv run python examples/example_data.py all      # build everything missing
```

Licences: UN/LOCODE, Natural Earth, USGS and NOAA data are public domain or free to use;
Overture's transportation and land use are ODbL (© OpenStreetMap contributors, Overture
Maps Foundation); the HDX population grid is CC BY 4.0.

## Notebooks

Synthetic data (nothing to download):

- **01_quickstart.py** — the whole API on one map: a category filter, the rows in view,
  the rows in a drawn polygon. Then each synthetic dataset type in its own map.
- **02_time_filtering.py** — 6M timestamped points with a brushable time histogram;
  filtering stays exact on the aggregated (zoomed-out) view.
- **03_benchmark.py** — pick a row count / storage encoding / temporal type and measure
  build + render time as the dataset grows.

Real data:

- **04_points.py** — circle + text layers over the world's ports, filtered by how they
  connect inland and by continent; ports in view by country, ports in a polygon.
- **05_lines.py** — every road, path and railway in the Benelux (**4.2M segments**),
  filtered by road type; km of network in view, named roads crossing a polygon.
- **06_polygons.py** — land use across the Benelux (**1.4M polygons**), filtered by
  subtype; land use in view, and inside a drawn polygon (clipped hectares).
- **07_heatmap.py** — California seismicity weighted by magnitude, filtered by event type
  (earthquakes vs quarry blasts) and magnitude.
- **08_earthquakes.py** — one dataset styled richly (size by magnitude, colour by depth)
  with a synced time-range control (`m.controls()`), a synced selection-mode select, and
  polygon/click selection returning the underlying quakes. Has a marimo-studio dashboard
  view (`examples/__marimo__/studio/08_earthquakes`, served at `/dashboard/`): the brush
  and the mode show the same in the notebook and the view.
- **09_multi_layer.py** — several layers on one map around the Port of Rotterdam:
  separate sources (fill + line + circle), and a single mixed-geometry source via
  `add_geometry_layer`.
- **10_population.py** — Australia's population on a 30 m grid (**13M points**); brush
  the population histogram, count the people in view or in a drawn polygon.
- **11_ais.py** — a day of vessel traffic in US waters (**8.8M positions** as 344k hourly
  track pieces): brush a time window, filter by vessel type, click a track to identify the
  vessel, draw a polygon to list who crossed it.
- **12_overture.py** — global buildings and places straight from Overture Maps' public
  GeoParquet, no extract at all: coarse zooms render from a small local tile cache built
  over a bounding box; zooming in streams full detail live from their S3.
- **14_vector_tiles.py** — the same data rendered as vector tiles (the default) and as
  GeoJSON, side by side.
- **15_wasm_tiles.py** — a pre-built tile set read back with no spatial extension, as
  exported to a WebAssembly page by `scripts/export_wasm_demo.py`.
- **17_vessel_trajectories.py** — dynamic layers: every vessel's last 2 hours as a tile set,
  fading back in time; click one and Python fills a layer with its five days of trajectory
  and a labelled dot at its latest position, for a time window brushed on a histogram,
  with a vessel type filter and a layer control. The data is read over HTTP from a git
  repository.
- **18_live_remote.py** — no local data: USGS's live feed of the past 30 days of
  earthquakes, read from its URL by a SQL query, with a refresh button that rebuilds
  only when the feed changed.

Jupyter:

- **jupyter/earthquakes.ipynb** — the 08 dataset in JupyterLab with `JupyterMap`: the map
  and its time and magnitude histograms and layer control laid out together
  (`m.layout()`), and live tables of the quakes in view, in a drawn polygon and at a
  click (`m.selection_output`, `m.on_selection`). Run it with JupyterLab installed in the
  project's environment (`uv run --extra jupyter jupyter lab`), see
  docs/user_guide/jupyter.md. The docs site runs the same notebook in JupyterLite
  (`scripts/export_jupyterlite.py`), from a pre-built tile set.

Shiny:

- **shiny/app.py** — the 08 dataset as a Shiny for Python app with `ShinyMap`:
  brushable time and magnitude histograms, a selection-mode control, the layer control and a table
  that follows the map. `uv run --extra shiny shiny run examples/shiny/app.py`. The docs
  site runs the same file in the browser with shinylive (`scripts/export_shinylive.py`),
  reading a pre-built tile set; see docs/user_guide/shiny.md.

Most notebooks end with an `m.debug_summary()` cell reporting what the renderer did on
the last view update.

Simplification is automatic — just `add_data` then a layer. The default policy keys off
geometry complexity (vertex density), so sparse points stay full while vertex-heavy
lines/polygons are pre-simplified for zoomed-out views and shown in full when you zoom in.

Styling is set with the per-type layer helpers, e.g.
`m.add_circle_layer(src, colormap="Bold", color_by="category", size=4, size_by="value")`,
`m.add_line_layer(..., width=..., width_by=...)`, `m.add_fill_extrusion_layer(..., height=..., height_by=...)`,
`m.add_text_layer(..., text_by=...)`, `m.add_heatmap_layer(..., weight_by=...)`. `color`
takes a solid colour (hex / named); `colormap` a palette name for `color_by`.
