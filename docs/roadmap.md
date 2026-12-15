---
title: Roadmap
---

# Roadmap

What could come next. No planned order. Mapso is a work in progress - the API might change.

## WebAssembly

A WASM page can show and query a tile set built beforehand, but not build one: that needs
DuckDB's spatial extension, which has no build for Pyodide yet.

- **Build maps in the browser**, as soon as a spatial extension for Pyodide exists
  (`scripts/check_wasm_extensions.sh` checks for one), or by compiling it for Pyodide
  ourselves. Vector tiles in WASM come with it, instead of the GeoJSON the WASM demos
  use now.
- **Re-aggregate tile sets per screen bin**, so a set with many category combinations
  sends no more features than the native render.
- **Export partitioned and Overture sources** as tile sets.
- **A "web" export profile** that keeps a tile set within static hosting limits, for
  large demos.
- **Slimmer GeoJSON in WASM**: send only the properties the layers, tooltips and
  filters use.

## Larger than memory

- **Build from a scan of the input** instead of a copy of it in a DuckDB table.
- **Spatial partitioning** (geohash or H3), so a viewport reads only the files it covers.
- **A required filter** as an alternative to overriding the size guard: e.g. a dataset
  partitioned by day, shown a few days at a time.
- **A Spark + Sedona build backend**, for inputs too big for one machine.
- **Write tiles straight to cloud storage** (`az://`, `s3://`): `parquet_url=` reads
  them from there, but writing them is up to you.

## Data and layers

- **PMTiles as an input**: e.g. Overture's own PMTiles for coarse zooms, with full
  resolution read from its GeoParquet.
- **H3 cells at any resolution**, derived from any geometry.
- **Filters on dynamic layers.**
- **ibis on DuckDB without the Arrow round trip**: share the connection instead.

## Notebooks and apps

- **Publish to PyPI**, so `pip install mapso` works and WASM notebooks can install it.
- **Test in VS Code and Colab notebooks.** JupyterLab is verified; both run anywidgets,
  so the Jupyter map should work there as it is.
- **Voilà**, to serve a Jupyter notebook as an app: the Jupyter map, checked and
  documented there.
- **Solara and Panel**: both can show anywidgets. Each needs a thin wrapper, like the
  Shiny one, that turns map events into the framework's reactive state.
- **Warn when a marimo cell that adds data to a map also displays it**: the map belongs
  in a cell of its own.
- **Streamlit is not planned**: it has no anywidget support.

## Docs and examples

- **Vessel trajectories in Jupyter and Shiny**, as the earthquakes example already is.
- **A fuller API reference**, and more diagrams.
- **Test the Docker deployment** in `examples/deploy/`.
