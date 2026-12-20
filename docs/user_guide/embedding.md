# Embedding a map in a website

A mapso map can leave the notebook in several ways. They differ in where Python runs, how much
data they can carry, and how much of the map still works.

| Route | Python runs | Data | Filters, controls, selections | Hosting |
|---|---|---|---|---|
| [Studio dashboard (WASM)](#1-a-full-screen-marimo-studio-dashboard-wasm) | in the browser (Pyodide) | a prebuilt tile set, downloaded whole | yes | any static host with CORS |
| [Notebook page (WASM)](#2-a-marimo-notebook-page-wasm-in-an-iframe) | in the browser (Pyodide) | a prebuilt tile set, downloaded whole | yes | any static host |
| [Hosted marimo app](#3-a-hosted-marimo-app-python-server) | on your server | anything mapso reads | yes, all of mapso | a server or container |
| [Static PMTiles page](#4-a-static-page-with-no-python-pmtiles) | nowhere (built ahead) | one PMTiles file, read by range requests | no: pan, zoom, hover | any static host with Range support |

All four can sit in another page with an `<iframe>`:

```html
<iframe src="https://your.site/map/" style="width: 100%; height: 520px; border: 0"
        allow="fullscreen"></iframe>
```

## 1. A full-screen marimo-studio dashboard (WASM)

A marimo-studio view of a notebook, exported with
`marimo-studio view export --runtime wasm`, is a designed page whose notebook runs in the
browser. The [earthquakes demo app](../examples/earthquakes/dashboard.md) is one: a full-screen iframe of
`examples/studio/08_earthquakes/dashboard/`.

Building a pyramid needs DuckDB's spatial extension, which has no Pyodide build yet, so the
page cannot call `add_data`. Build the tiles natively with `Map.export_tiles`, put them in the
notebook's `public/` folder, and read them in the page with `Map.add_tiles`. Filters, synced
controls, and bounds, polygon and click selections all work there. The map renders as GeoJSON,
because vector tiles need the spatial extension too.

`scripts/export_wasm_demo.py` does the whole export. Register the notebook in its `DEMOS`, with
a `prepare` function that builds the tile sets. `uv run python scripts/build_docs.py` publishes
each demo with the docs. Two things to know:

- Studio runs the notebook in a worker started from a `data:` URL, so `mo.notebook_location()`
  can't find `public/`. The export writes the view's absolute URL into the notebook's
  `PUBLIC_URL = None` line.
- The worker's origin is opaque, so the host must send `Access-Control-Allow-Origin`.
  GitHub Pages and `scripts/serve_site.py` send it. `zensical serve` and `python -m http.server`
  don't.

The first visit downloads Pyodide and its packages (about 100 MB, then cached by the browser),
and each tile set file is downloaded whole on first read. Keep the data to what a browser tab
holds comfortably: tens of thousands of features, not millions.

## 2. A marimo notebook page (WASM) in an iframe

The same notebook, exported as a plain page:

```bash
marimo export html-wasm examples/15_wasm_tiles.py -o site/ --mode run --no-show-code
```

Copy the notebook's `public/` folder (its tile sets) next to the export; the page installs
mapso from PyPI. `mo.notebook_location()` is the page's URL here, so no `PUBLIC_URL` is
needed and the host does not need CORS headers. It has the same capabilities and limits as the
Studio view, laid out as a notebook. `scripts/build_docs.py` publishes this export of every demo
at `docs/demos/{name}/` (code shown), with an editable copy (`--mode edit`) at
`docs/demos/{name}/edit/`. Prefer `--mode run` for an embedded page: the editor costs about
400 MB more of browser memory.

## 3. A hosted marimo app (Python server)

For data too big for a browser, or anything that needs `add_data`, Overture streaming or vector
tiles, run the notebook as an app on a server:

```bash
marimo run examples/08_earthquakes.py --host 0.0.0.0 --port 8080 --headless
```

Each visitor gets their own Python session. That's the whole of mapso, but memory and CPU are
per visitor, so size the machine for concurrent sessions (see `Map(memory_limit=...)`). A
container is the usual way to ship it:
[`examples/deploy/`](https://github.com/abrichardson00/mapso/tree/main/examples/deploy) has
a Dockerfile serving `examples/18_live_remote.py` on port 7860, which is what a Hugging Face
Space (Docker SDK) expects, and its README has the Space settings.

Build tile pyramids into the image, or a mounted volume, with `add_data(persist_parquet_files=True)`.
The build cache then reuses them, and a new session doesn't rebuild.

## 4. A static page with no Python (PMTiles)

`Map.export_html` writes a page that needs nothing but a static host. The map's vector tiles
go into one [PMTiles](https://docs.protomaps.com/pmtiles/) file. The page is plain
[MapLibre GL JS](https://maplibre.org) plus the pmtiles protocol, drawing the map's current
layers:

```python
m = Map()
m.add_data("quakes", "data/california_earthquakes.parquet")
m.add_circle_layer("quakes", color_by="Depth", size_by="Magnitude",
                   tooltip=["Place", "DateTime", "Magnitude"])
m.export_html("quakes", "site/quakes")    # site/quakes/index.html + quakes.pmtiles
```

`examples/16_static_embed.py` is this example as a notebook. It needs the `pmtiles` package
(`pip install pmtiles`). The page:

- reproduces each layer's paint, layout, visibility and client-side filter, the basemap
  (light/dark following the visitor's system setting when the map's theme is `"auto"`), the
  projection, and the hover tooltips (`tooltips=False` drops them)
- holds the same tiles the live map serves, one pyramid level per zoom, and at each zoom
  every tile a feature touches
- has no filters, controls or selections: nothing behind it can re-query the data

The browser fetches only the parts of the file it needs, with HTTP Range requests. GitHub
Pages, S3, Netlify and nginx all support them. `file://` and `python -m http.server` don't. To
preview locally, run `uv run python scripts/serve_site.py site/quakes`.
`scripts/check_static_embed.py` checks a page in headless Chromium.

### What goes in the file

`Map.export_pmtiles(name, path, ...)` writes the file on its own. Its options:

- `min_zoom` and `max_zoom`: the zoom range written. MapLibre over-zooms the last level. By
  default `max_zoom` is one past the pyramid's top level for point data: the first zoom that
  reads full resolution, which over-zooms exactly. For lines and polygons it's three past the
  top, because vertices are quantised to each tile's grid and over-zooming magnifies that.
- `max_tiles` (default 20,000): the tile count is estimated before anything is encoded, and
  an explicit `max_zoom` over the cap raises. Counts grow about 4x per zoom. The default
  `max_zoom` instead stops at the deepest zoom that fits.
- `filtered` (default `True`): active server-side filters apply, as they do to the live tiles,
  so the file holds what the map shows. `filtered=False` snapshots every row.
- `layers` and `columns`: which MVT layers (`features`, `centroids`) and which properties to
  write. `export_html` passes only what its layers and tooltips read, which keeps the file
  small. Unused tooltip columns are often most of its size.

The earthquakes example (64k points, z0-10) writes about 1,100 tiles and 5 MB in under 20
seconds.

### Using the file in your own MapLibre map

The archive's metadata lists its two layers and their fields (`vector_layers`), its bounds,
centre and zoom range. Line and polygon layers draw `features`. Circle, heatmap and text layers
draw `centroids`, one point per feature:

```js
import { Protocol } from "pmtiles";
maplibregl.addProtocol("pmtiles", new Protocol().tile);

map.addSource("quakes", { type: "vector", url: "pmtiles://https://your.site/quakes.pmtiles" });
map.addLayer({
  id: "quakes", type: "circle", source: "quakes", "source-layer": "centroids",
  paint: { "circle-radius": 3, "circle-color": "#2c877e" },
});
```

Aggregated levels carry `n_geoms_aggregated`, the number of features behind each one. Size by
it to show density.

## 5. Jupyter and Shiny

A mapso map is an anywidget, so it also works in Jupyter (and in Voilà dashboards built from a
notebook) and in Shiny for Python apps. Like the hosted marimo app, both need a Python server.
They are covered on their own pages.
