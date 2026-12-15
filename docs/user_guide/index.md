# Getting started

## Install

```bash
uv add "mapso[marimo]"         # or mapso[jupyter], mapso[shiny]
# pip install "mapso[marimo]"  # with pip
```

The extras: `marimo` (the marimo wrappers), `jupyter` (JupyterLab, in the same
environment as mapso so it sees the widget extensions), `shiny` (Shiny apps), `static`
(PMTiles export), `ibis` (ibis tables as input).

## A first map

```python
from mapso.marimo import Map

m = Map()
m.add_data("quakes", "earthquakes.parquet", selected_by=["bounds", "polygon", "click"])
m.add_circle_layer("quakes", colormap="Hokusai1", color_by="depth", size_by="magnitude")
m        # the last expression of a marimo cell shows the map
```

`add_data` builds the source: it finds the geometry, plans the zoom levels, aggregates
each level and writes the levels to parquet. That takes seconds for a hundred thousand
rows and minutes for tens of millions. After that, each tile the map asks for is a small
DuckDB query.

## What `add_data` accepts

| input | example |
|---|---|
| a dataframe | polars (eager or lazy), pandas, geopandas, pyarrow |
| a file, glob or directory | `"roads/*.parquet"`, `"ports.csv"`, `"countries.geojson"` |
| a URL | `"https://.../file.parquet"`, `"s3://bucket/key/*.parquet"`, `"az://..."`, `"gs://..."` |
| SQL | `"SELECT * FROM read_parquet('trips.parquet') WHERE fare > 10"` |
| DuckDB | a `DuckDBPyRelation`, or `(connection, "table")` |
| ibis | a table on any ibis backend (Postgres, BigQuery, Snowflake, ...) |

The geometry is found for you: a GEOMETRY column, WKB, WKT, GeoJSON, H3 cells, or
longitude/latitude columns (`lon`/`lat`, `pickup_lon`/`pickup_lat`, `x`/`y`...). Pass
`geometry=` to choose it yourself, and `crs=` if it isn't WGS 84. Every decision is
logged: `from mapso.logs import configure_logging; configure_logging("INFO")`.

Files, URLs and queries are read by DuckDB directly, never through a dataframe in
Python, so prefer them to a dataframe for big inputs.

## Layers

```python
m.add_circle_layer("quakes", color_by="depth")
m.add_line_layer("roads", colormap="Bold", color_by="class", width=1)
m.add_fill_layer("countries", color_by="continent", opacity=0.5)
m.add_heatmap_layer("quakes")
m.update_layer("quakes_circle_layer", colormap=["#00796b", "orange"], size=2)
```

A colormap is a [pypalettes](https://python-graph-gallery.com/color-palette-finder/)
name, or a list of colours to blend. See [Controls](controls.md) for widgets that do
the same restyling.

## Filters

```python
m.add_filter("quakes", "magnitude", filter_type="range")
m.add_filter("quakes", "type", filter_type="multiselect")
controls = m.controls()   # a synced widget per filter
```

Columns with few distinct values become dimensions of the zoom pyramid, so filtering
on them is exact at every zoom. A filter that matches few features in view shows the
real features rather than aggregates.

## Query the map back

| method | returns |
|---|---|
| `get_data_in_bounds(name)` | every raw feature in the viewport |
| `get_data_in_bounds(name, full_resolution=False)` | what is drawn in the viewport (one row per screen bin): cheap at any zoom, for really big data |
| `get_data_in_polygons(name)` | raw features inside the drawn polygons |
| `get_clicked_data(name)` | features under the last click, nearest first |
| `get_selection(name, mode)` | any of the above, by mode; `"latest"`: the click or the polygons, whichever came last |

Each is a lazy DuckDB relation, with every active filter applied: chain more SQL
(`.filter()`, `.aggregate()`), then `.pl()` or `.df()`. The source must name the
selection kinds it allows in `add_data(selected_by=...)`.

In marimo, a cell that references the map re-runs on every pan, zoom, draw and click,
so `m.get_selection(...)` in a cell is a live query. For work that should run only when
the selection changes (a click, a polygon drawn, edited or deleted), read it from
`m.selection_state(name)` instead: a marimo state holding a `Selection(mode, data)`.
Bind it to a name in the map's cell and keep `m` out of the cell that reads it:

```python
selection = m.selection_state("ships")   # the cell that builds the map

picked = selection()                      # re-runs on a new selection, not on a pan
picked.data.limit(10).pl()
```

## Dynamic layers

A dynamic source holds data you replace from Python. Use it for results: a query on
another source, a model's output, the neighbours of a clicked feature.

```python
vessel = m.add_dynamic_data("vessel", selected_by="polygon")
m.add_circle_layer("vessel", color_by="speed_knots")

vessel.set_data(f"SELECT * FROM 'positions.parquet' WHERE mmsi = {mmsi}")
vessel.clear()
```

`set_data` accepts anything `add_data` does. Its data goes to the browser whole on each
call, so keep it to thousands of features. `clear()` (or `set_data(None)`) empties the
source; empty data keeps its columns, so a layer coloured or labelled by one keeps
working. `m.set_data(name, ...)` does the same as the handle; in marimo the handle lets a
cell update the layer without naming `m`, so it doesn't re-run on every pan. Dynamic
sources support selections but not filters. `examples/17_vessel_trajectories.py` follows
a vessel clicked on the map.

## Caching builds

By default a build goes to a temporary folder and is rebuilt every run.
`add_data(persist_parquet_files=True)` keeps it in `temp/{name}/` and reuses it while
the input and options are unchanged: the input's fingerprint is a hash of its rows, or
of a file's size and modification time. `m.refresh(name)` rebuilds only if the input
changed.

## Where next

- [Controls](controls.md): synced filter and layer widgets, dashboards
- [Overture Maps](overture.md): stream Overture's global datasets
- [Jupyter](jupyter.md) and [Shiny](shiny.md)
- [Embedding](embedding.md): put a map on a website
- The notebooks in [`examples/`](https://github.com/abrichardson00/mapso/tree/main/examples)
