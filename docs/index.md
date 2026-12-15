---
hide:
  - navigation
  - toc
---

<div class="mapso-hero" markdown>

# mapso

A map widget for python with its own in-process DuckDB tile server.

</div>

<!-- the example gallery: javascripts/gallery.js renders it from
     assets/gallery/gallery.json (scripts/gallery.py writes it from docs/gallery.toml) -->
<div class="mapso-gallery" data-src="assets/gallery/gallery.json"></div>

## Features

<div class="mapso-features" markdown>
- **👍 An [anywidget](https://anywidget.dev).** Works with marimo and
  [Jupyter](user_guide/jupyter.md) notebooks or [Shiny](user_guide/shiny.md) apps.
  Support for VS Code, Colab, and more are in the [roadmap](roadmap.md#notebooks-and-apps).
- **👍 Exportable to WebAssembly[*](roadmap.md#webassembly).** Export a built map as a
  static page - Python, DuckDB and mapso can run in the reader's browser, with no server
  behind it. 
- **👍 Query the map.** Get the rows under a click, inside a drawn polygon or in the
  viewport, as lazy DuckDB relations (dataframes via `.pl()` / `.df()`).
- **👍 Dynamic layers.** Layers whose data you replace from Python whenever you like, e.g. updated when certain layers are clicked.
- **👍 Controls.** Synced widgets to restyle layers (colour, palette, size,
  layer type) and filter them (histograms you drag across to pick a range, category lists) - the same state in
  every view of the map.
- **👍 Big datasets, many formats.** Provide a dataframe, file (parquet, CSV, GeoJSON, anything GDAL reads), SQL query or an ibis table. It is built once into a
  zoom pyramid of parquet files (live on disk, not memory), and only the tiles in view are read and sent to the browser.
  Specify extra partitions for the build if further optimization is needed.
- **👍 Data needn't live on your machine.** Build from a URL on http or s3/gs/az blob storage. The generated tiles can be stored and read 
  remotely too, like the [vessel example](examples/vessels/dashboard.md) showcases.



</div>

## Getting started

Install mapso.

```bash
uv add "mapso[marimo]"  # or mapso[jupyter], mapso[shiny], or pip install
```

Add your data and a layer. With no options, the layer picks its own styling.

```python
from mapso.marimo import Map  # or mapso.jupyter / mapso.shiny

m = Map()
# a dataframe, a path or glob, a URL (http, s3, gs, az), a SQL query, an ibis table...
m.add_data("quakes", "earthquakes.parquet", selected_by=["bounds"])
m.add_circle_layer("quakes")  # can add 'color', 'color_by', 'opacity_by' etc here if you want
```

Show the layer controls in a notebook cell (change color, size, opacity etc).

```python
m.layer_control()
```

Show the map in its own notebook cell.
```python
m
```

Query what is in view. In marimo, this cell re-runs every time the map moves.

```python
m.get_data_in_bounds("quakes").pl()
```

In Jupyter the reactive logic is less slick, but you can add an output that redraws itself as the map moves (see [Jupyter](user_guide/jupyter.md)).

```python
m.selection_output("quakes", "viewport")
```

## Further reading

- [Why another Python map library?](blog/why-mapso.md)
- [How it works](user_guide/how_it_works.md)
