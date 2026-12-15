# mapso

A MapLibre map widget with its own in-process DuckDB tile engine: millions of features,
fast at every zoom, and back out as dataframes for whatever you select.

- **Big data that needn't live on your machine.** Hand it a dataframe, a file, a URL
  (http, s3, gs, az), a SQL query or an ibis table. It is built once into a zoom
  pyramid of parquet tiles, and only the vector tiles in view reach the browser.
- **Query the map back.** The rows under a click, inside a drawn polygon or in the
  viewport, as lazy DuckDB relations. In [marimo](https://marimo.io) the cells using them
  re-run on every interaction; Jupyter and Shiny are supported too.
- **Dynamic layers** whose data you replace from Python, e.g. a query re-run on each click.
- **Synced controls** to restyle and filter layers, Kepler.gl-style, the same in every
  view of the map.
- **Exportable to WebAssembly\*:** a built map runs in a static page, with no server.

\* A WASM page shows pre-built tile sets; building a map in the browser waits on DuckDB's
spatial extension for Pyodide. See the [roadmap](https://abrichardson00.github.io/mapso/roadmap/).

**[Docs and live demo](https://abrichardson00.github.io/mapso/)**

## Install

```bash
uv add "mapso[marimo]"         # or mapso[jupyter], mapso[shiny]
# pip install "mapso[marimo]"  # with pip
```

## Quickstart

```python
from mapso.marimo import Map

m = Map()
m.add_data("quakes", "earthquakes.parquet", selected_by=["bounds", "polygon", "click"])
m.add_circle_layer("quakes", color_by="depth", size_by="magnitude")
m.add_filter("quakes", "time", filter_type="range")
m                                                # show the map

controls = m.controls()                          # per filter: a histogram to drag a range on
m.get_data_in_polygons("quakes").pl()            # in another cell: re-runs on each draw
```

In Jupyter import `Map` from `mapso.jupyter`, in Shiny from `mapso.shiny`; the API is
the same. `m.export_html("quakes", "site/")` writes a static map for any website.

## How it works

`add_data` reads the input into DuckDB (spatial extension), finds the geometry, plans a
range of zoom levels and aggregates each one: points become count-weighted points per
screen bin, lines and polygons simplified unions, grouped by the low-cardinality columns
so filters stay exact. Each level is written to parquet. The browser asks for vector
tiles over the widget's own connection to Python (there is no HTTP server), and DuckDB
answers each one from the pyramid with `ST_AsMVT`. Zoomed in, or under a narrow filter,
the tiles carry the real features.

## Examples

`examples/` has marimo notebooks over public data, from 12k ports up to 4.2M Overture
road segments, 8.8M AIS positions and 13M population cells:

```bash
uv sync
uv run marimo edit examples/17_vessel_trajectories.py
```

See [examples/README.md](examples/README.md).

## Development

```bash
uv sync                 # install (editable)
uv run pytest           # tests
uv run python scripts/build_docs.py --serve   # docs site + WASM demos
(cd js && npm install && npm run build)        # rebuild the widget's JS bundle
```

`AGENTS.md` describes the architecture in detail.

## License

MIT
