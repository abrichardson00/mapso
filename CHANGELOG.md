# Changelog

All notable changes to mapso. Versions follow [semantic versioning](https://semver.org/),
0.x style: while the version starts with 0, a minor release (0.2.0) may break the API and
a patch release (0.1.1) only fixes. Changes to the tile-set format (`Map.export_tiles` /
`Map.add_tiles`) are called out, since a tile set built by one version is read by another.

## Unreleased

- Lighter in WebAssembly: a tile-set map no longer imports polars or matplotlib (in
  Pyodide each costs tens to hundreds of MB of browser memory). matplotlib is no longer a
  dependency; colours and colormaps are computed by mapso itself, with the same values.
- Internal column stats (`source.columns[...]["histogram"]`, `distinct_values`) are plain
  lists rather than polars frames/series.
- Docs site: the notebook demos run read-only (code shown), with an editable copy linked
  from each.

## 0.1.0

First release.

- `Map` for marimo (`mapso.marimo`), Jupyter (`mapso.jupyter`), Shiny (`mapso.shiny`) and
  plain Python (`mapso`).
- `add_data` from dataframes (polars, pandas, geopandas, pyarrow), files and URLs (CSV,
  parquet/GeoParquet, JSON, GDAL formats; local, http(s), s3, gs, az), SQL queries, DuckDB
  relations and ibis tables, built into a zoom pyramid of parquet tiles.
- Vector tiles over the widget's comm (`render="mvt"`), or GeoJSON (`render="geojson"`).
- Selections back as DuckDB relations: viewport, drawn polygons, clicks.
- Filters with synced controls (histogram brushes, category lists) and crossfilter counts;
  a synced layer control.
- Dynamic layers (`add_dynamic_data` / `set_data`), Overture Maps (`add_overture`).
- Tile sets (`export_tiles` / `add_tiles`) that run in WebAssembly (Pyodide), and static
  exports (`export_pmtiles`, `export_html`).
- Tile-set format version 1 (`tileset.json`), build format version 4.
