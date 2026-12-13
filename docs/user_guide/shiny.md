# mapso in Shiny

mapso's map and its controls are anywidgets, so [Shiny for Python](https://shiny.posit.co/py/)
shows them through [shinywidgets](https://github.com/posit-dev/py-shinywidgets).
`mapso.ui.shiny.ShinyMap` adds the Shiny half: the map's interactions and filter
changes become reactive values, so a table or a plot re-renders when the reader pans,
zooms, draws, clicks or brushes a histogram.

```bash
pip install mapso shiny shinywidgets
```

## A map, a filter and a table

```python
from shiny import App, render, ui
from shinywidgets import output_widget, render_widget

from mapso.ui.shiny import ShinyMap

app_ui = ui.page_sidebar(
    ui.sidebar(output_widget("magnitude", fill=False, fillable=False),
               output_widget("layers", fill=False, fillable=False)),
    ui.card(output_widget("map", height="480px")),
    ui.output_data_frame("table"),
)


def server(input, output, session):
    m = ShinyMap(height=480)
    m.add_data("quakes", "earthquakes.parquet", selected_by=["bounds", "polygon", "click"])
    m.add_circle_layer("quakes", color_by="Depth", size_by="Magnitude")
    m.add_filter("quakes", "Magnitude", filter_type="range")

    magnitude_control = m.controls()[("quakes", "Magnitude")]
    layer_control = m.layer_control()

    @render_widget
    def map():
        return m.widget

    @render_widget
    def magnitude():
        return magnitude_control

    @render_widget
    def layers():
        return layer_control

    @render.data_frame
    def table():
        # re-runs on every pan/zoom/draw/click and every filter change
        return m.selection("quakes").limit(1000).pl()


app = App(app_ui, server)
```

`examples/shiny/app.py` is the full version, with a selection-mode control (viewport,
drawn polygons or the last click):

```bash
uv run --with shiny --with shinywidgets shiny run examples/shiny/app.py
```

## In the browser, with shinylive

The same app runs with no server at all in the [Shiny demo app](../examples/earthquakes/shiny.md):
[shinylive](https://shiny.posit.co/py/get-started/shinylive.html) runs Shiny in the
reader's browser (Pyodide), and mapso runs there with it. Pyodide's DuckDB has no spatial
extension to build tiles with, so a shinylive app reads a tile set built beforehand:

```python
import sys

def server(input, output, session):
    m = ShinyMap(height=460)
    if sys.platform == "emscripten":  # in the browser: the pre-built tiles, by URL
        m.add_tiles("quakes", "https://example.org/tiles/quakes",
                    selected_by=["bounds", "polygon", "click"])
    else:                             # natively: build them
        m.add_data("quakes", "earthquakes.parquet", selected_by=["bounds", "polygon", "click"])
```

Build the tile set natively with `Map.export_tiles(name, directory)` and host it next to
the app. It is read with HTTP range requests, so a viewport fetches only the parts of
the files it needs (the host must answer Range requests, as GitHub Pages does). Viewport,
polygon and click selections and filters all work on a tile set. What doesn't: building
from raw data, and re-aggregating per screen bin (see the [roadmap](../roadmap.md)).

`scripts/export_shinylive.py` is how this site exports the example. Two details it
handles, which you'd also need in your own export:

- mapso isn't on PyPI yet, so its source is copied into the app folder (shinylive
  bundles every file there), and its dependencies are listed in `requirements.txt`.
  maplibre and pypalettes are installed from PyPI when the page loads, so the reader's
  network must reach pypi.org.
- `requirements.txt` also names maplibre's own dependencies (anywidget, branca, jinja2,
  pydantic). shinylive copies only the Pyodide packages it can see a need for, and these
  only turn up when the page installs maplibre; unnamed, they fail to load.

## Reactivity

| call                                  | re-runs the reactive context that calls it when                     |
| ------------------------------------- | ------------------------------------------------------------------- |
| `m.interactions()`                    | the view changes, the map is clicked, a polygon is drawn/edited/deleted |
| `m.filters_changed()`                 | a filter changes (a control in the page, or code)                   |
| `m.changed()`                         | either of the above                                                 |
| `m.selection(source, mode)`           | either of the above, and the mode control when `mode` is one        |
| `m.selection_calc(source, mode)`      | the same, as a `reactive.calc` several outputs can share            |

`selection` returns `Map.get_selection`'s lazy DuckDB relation: raw features in the
viewport (`"viewport"`), in the drawn polygons (`"polygons"`) or at the last click
(`"click"`), with every filter applied. Materialise it with `.pl()` or `.df()`, or
aggregate it in SQL first (`.count("*")`, `.aggregate(...)`). Pass
`m.selection_mode_control(source)` as `mode` to let the reader choose.

## Things to know

- **Build the map in the server function.** shinywidgets opens a widget's comm in the
  session that constructs it, so each session gets its own map. The data is built once
  per session (64k earthquakes take a second or two). For a large input, pass
  `persist_parquet_files=True` so a later session reuses the cached tiles instead of
  rebuilding them. Two sessions that start at the same moment both build into the same
  directory, so warm the cache before you deploy.
- **Build the controls in the server function too**, not inside a `@render_widget`:
  shinywidgets closes a widget created by a render function when that function re-runs.
  `m.controls()` and `m.layer_control()` return the same widgets every time.
- **Vector tiles need no tile server.** The browser asks for each tile over
  shinywidgets' comm and Python answers with the MVT bytes. shinywidgets carries binary
  data as base64 inside Shiny's websocket messages, so a tile costs about a third more
  on the wire than in Jupyter or marimo.
- Each tile request is a Shiny input event, answered after Shiny's reactive flush. A
  slow output (a big table) delays the tiles behind it, so keep outputs that follow the
  map cheap: aggregate or `.limit()` the selection.
