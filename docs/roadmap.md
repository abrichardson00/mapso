---
title: Roadmap
---

# Roadmap and limitations

What mapso does today, where it stops short, and what is planned. mapso is alpha
software: the API may still change.

## WebAssembly

A map **built** with the full library can be **shown** in the browser with no server:
`Map.export_tiles()` writes a source's tile pyramid as a tile set, and `Map.add_tiles()`
reads it back, in a marimo notebook exported to WebAssembly or a marimo-studio dashboard.
The [earthquakes demo](examples/earthquakes/dashboard.md) runs this way: zooming, synced filter
controls, crossfilter counts, and viewport, polygon and click selections all run in
the page. Dynamic layers (`add_dynamic_data` / `set_data`) work there too, on shapely
instead of the spatial extension: the [vessel trajectories demo](examples/vessels/marimo.md)
fills two of them on each click, from a parquet file read over HTTP.

What doesn't work in the browser yet, and why:

- **Building a map from raw data.** The build (geometry parsing, the zoom pyramid,
  vector tiles) needs DuckDB's spatial extension, and DuckDB publishes no build of it
  for Pyodide, the Python that runs in the browser. Its WebAssembly builds for
  DuckDB-Wasm (the JavaScript package) don't link into Pyodide's DuckDB. So a WASM page
  can only show tile sets made beforehand.
- **Vector tiles.** Without spatial, a WASM map renders GeoJSON instead of vector
  tiles, and pushes each view's features as one message. That is fine for tens of
  thousands of features but slower for large views.
- **Re-aggregating per screen bin.** A tile set is drawn as stored, one row per bin and
  category, so a set with many category combinations sends more features than the
  native render would. Counts stay exact.
- **Partitioned and Overture sources** can't be exported as tile sets yet.

A tile set read from a URL fetches only the parquet row groups in view (HTTP range
requests), and tiles are written in Hilbert order so a city-sized viewport touches few
of them: on 4.2M Benelux road segments, a view of Amsterdam fetches ~8 MB.

For a map with no Python at all, `Map.export_html()` writes a PMTiles file and a plain
MapLibre page (see [Embedding](user_guide/embedding.md)): no queries, but it loads at once
and works on any static host.

Planned:

- A "web" export profile that keeps a tile set within static hosting limits, for large
  demos on this site.
- Building maps in the browser, as soon as a spatial extension for Pyodide exists.
  `scripts/check_wasm_extensions.sh` checks for one.

## Larger than memory

mapso never needs your data as a dataframe in Python: files, URLs, queries and database
tables are read by DuckDB directly. The build, though, starts by loading the input into
a DuckDB table, so:

- DuckDB's memory limit (40% of available memory by default, `Map(memory_limit=...)`)
  is enforced: past it, DuckDB **spills to disk** instead of failing.
- A guard stops inputs estimated over 2 GB by default, and suggests partition columns.
  `add_data(partitions=[...])` builds one partition at a time, so peak memory is the
  largest partition; `override_big_data_warning=True` turns the guard off.
- Memory used by GEOS geometry operations (unions of lines and polygons) sits outside
  DuckDB's limit.

Planned: build from a scan of the input instead of a copy of it, and spatial
partitioning, so a viewport reads only the files it covers.

## Notebooks and apps

- **marimo**: the main target. Cells re-run on map interactions, and controls are
  reactive marimo elements, in sync across every open view.
- **Jupyter**: verified in JupyterLab, with callbacks (`on_selection`) and
  self-refreshing outputs in place of marimo's re-running cells. It also runs in
  JupyterLite, from a tile set: see the [Jupyter example](examples/earthquakes/jupyter.md).
  VS Code works once its widget-script download is allowed; Colab isn't tested yet. See
  [Jupyter](user_guide/jupyter.md).
- **Shiny for Python**: through `shinywidgets`, with map events as reactive values.
  Tiles travel base64-encoded over Shiny's websocket (a third larger). It also runs
  serverless with shinylive, from a tile set, like the marimo WebAssembly demos: see the
  [Shiny demo app](examples/earthquakes/shiny.md) and [Shiny](user_guide/shiny.md).
- **Streamlit**: not planned for now. It has no anywidget support.

## Elsewhere

- Write tiles straight to cloud storage (`az://`, `s3://`). Today `parquet_url=` reads
  tiles from a URL, but writing them there is up to you.
- A Spark + Sedona build backend, for inputs too big for one machine.
- A required filter as an alternative to overriding the size guard: e.g. a dataset
  partitioned by day, shown a few days at a time.
