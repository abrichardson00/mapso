---
hide:
  - navigation
  - toc
---

<div class="mapso-hero" markdown>

# mapso

A MapLibre map widget with its own in-process DuckDB tile engine: millions of features,
fast at every zoom, and back out as dataframes for whatever you select.

</div>

<!-- the example gallery: javascripts/gallery.js renders it from
     assets/gallery/gallery.json (scripts/gallery.py writes it from docs/gallery.toml) -->
<div class="mapso-gallery" data-src="assets/gallery/gallery.json"></div>

## Features

<div class="mapso-features" markdown>

- **👍 Query the map.** Get the rows under a click, inside a drawn polygon or in the
  viewport, as lazy DuckDB relations (`.pl()`, `.df()`).
- **👍 Dynamic layers.** Layers whose data you replace from Python whenever you like, e.g. the
  result of a queried layer, recomputed on each click.
- **👍 Controls, Kepler.gl-style.** Synced widgets to restyle layers (colour, palette, size,
  layer type) and filter them (histogram brushes, category lists) - the same state in
  every view of the map.
- **👍 Big data that needn't live on your machine.** Hand it a dataframe, a file, a URL on
  http or s3/gs/az blob storage, a SQL query or an ibis table. It is built once into a
  zoom pyramid of parquet files, and only the tiles in view are sent to the browser.
  Specify extra partitions for the build if further optimization is needed.
- **👍 Exportable to WebAssembly[*](roadmap.md#webassembly).** Export a built map as a
  static page: Python, DuckDB and mapso run in the reader's browser, with no server
  behind it.
- **👍 Wherever you work.** A plain [anywidget](https://anywidget.dev): marimo,
  [Jupyter](user_guide/jupyter.md) or [Shiny](user_guide/shiny.md) apps.

</div>

## Getting started

Add your data and a layer. With no options, the layer picks its own styling.

```python
from mapso.ui.marimo import MarimoMap   # or mapso.map.Map in Jupyter

m = MarimoMap()
# a dataframe, a path or glob, a URL (http, s3, gs, az), a SQL query, an ibis table...
m.add_data("quakes", "earthquakes.parquet", selected_by=["bounds"])
m.add_circle_layer("quakes")  # can add 'color', 'color_by', 'opacity_by' etc here if you want
```

Show the layer controls, to restyle the layer from the page.

```python
m.layer_control()
```

Show the map from a notebook cell.
```python
m
```

Query what is in view. In marimo, this cell re-runs every time the map moves.

```python
m.get_data_in_bounds("quakes").pl()
```

## Further reading

- [Why another Python map library?](blog/why-mapso.md)
- [How it works](user_guide/how_it_works.md)
