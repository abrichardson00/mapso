# Jupyter

mapso's map is an [anywidget](https://anywidget.dev), so it runs in any Jupyter frontend
that runs ipywidgets. `JupyterMap` is the Jupyter flavour of the map: it displays
itself, and gives you callbacks and self-refreshing outputs for what the reader selects -
the piece marimo's reactivity gives you for free.

## Install

JupyterLab must run in the **same environment** as mapso, or at least see its frontend
extensions: the map's JavaScript is loaded by anywidget's and ipywidgets' JupyterLab
extensions, which are installed with them (`share/jupyter/labextensions`). Run
JupyterLab from somewhere else and every widget shows as text
(`MapWidget(map_options=...)`) with "Exception opening new comm" in the browser console.

```bash
pip install mapso jupyterlab          # or: uv add mapso jupyterlab
jupyter lab
```

In this repository, `uv run --extra jupyter jupyter lab`. A JupyterLab from another
environment (`uv run --with jupyterlab`, a global install) finds the extensions with
`JUPYTER_PATH=.venv/share/jupyter`.

In VS Code, install the extra into the project's environment (`uv sync --extra
jupyter`) and pick `.venv` as the kernel. VS Code asks for "ipykernel and pip" when the
environment has no ipykernel: it wants pip only to install ipykernel itself, so with uv
the sync is the answer. A later plain `uv sync` removes extras again; use `uv sync
--extra jupyter` (or `--all-extras`) to keep them.

## A map, its controls and its selection

```python
from mapso.ui.jupyter import JupyterMap

m = JupyterMap(height=560)
m.add_data("quakes", "quakes.parquet", selected_by=["bounds", "polygon", "click"])
m.add_circle_layer("quakes", color_by="Depth", size_by="Magnitude")
m.add_filter("quakes", "DateTime")                         # a brushable histogram
m.add_filter("quakes", "MagType")                          # a clickable value list

m.layout()      # the map, with every filter control and the layer control beside it
```

`m` on its own (or `display(m)`) shows just the map; `m.controls()`,
`m.layer_control()` and `m.selection_mode_control(source)` are ordinary ipywidgets to
place yourself. `m.layout(sidebar=[...], below=[...])` lays out your own choice.

Nothing in Jupyter re-runs on its own, so code that should follow the map is a callback.
`selection_output` is the ready-made one: an output that redraws whenever its selection
changes.

```python
m.selection_output("quakes", "viewport")    # the quakes in view: count + first rows
m.selection_output("quakes", "polygons")    # inside the drawn polygons
m.selection_output("quakes", "click")       # at the last click

def strongest(rel):                         # render= shows anything you return
    return rel.order("Magnitude DESC").limit(10).pl()

m.selection_output("quakes", "viewport", render=strongest)
```

For anything else, `on_selection` calls a function with the selection - a lazy DuckDB
relation of the raw features, filters applied (`.pl()` / `.df()` it) - each time it
changes: a pan or zoom for `"viewport"`, a drawn, edited or deleted polygon for
`"polygons"`, a click for `"click"`, either of those for `"latest"` (whichever the reader
used last), and any filter change for all of them.
Interactions that can't change it (a pan, for a polygon selection) don't call it.

```python
import ipywidgets as widgets

summary = widgets.HTML()

def summarise(rel):
    n, mean = rel.aggregate("count(*), avg(Magnitude)").fetchone()
    summary.value = f"{n:,} quakes in view, mean magnitude {mean or 0:.2f}"

stop = m.on_selection("quakes", summarise, mode="viewport")
summary
```

`mode` can also be `m.selection_mode_control("quakes")`: the callback then follows the
reader's choice. `on_selection` returns a function that unregisters the callback; a
callback registered again by a re-run cell runs twice. `selection_output` returns the
same output when its cell re-runs, so it does not pile up. A callback's error is printed
to stderr, not raised into the map (an output's error shows in the output). `on_update(fn)` and
`on_filter_change(fn)` are the lower-level hooks underneath.

`examples/jupyter/earthquakes.ipynb` is the whole thing on the California earthquake
catalogue.

## In the browser, with JupyterLite

The same notebook runs with no server in the [Jupyter example](../examples/earthquakes/jupyter.md):
[JupyterLite](https://jupyterlite.readthedocs.io) runs JupyterLab and a Python kernel
(Pyodide) in the reader's browser. Pyodide's DuckDB has no spatial extension to build
tiles with, so the notebook reads a tile set built beforehand, in a branch only the
browser takes:

```python
import sys

WASM = sys.platform == "emscripten"
if WASM:
    import piplite  # JupyterLite's package installer
    await piplite.install("mapso")

m = JupyterMap(height=560)
if WASM:
    m.add_tiles("quakes", "https://example.org/tiles/quakes", selected_by=[...])
else:
    m.add_data("quakes", "earthquakes.parquet", selected_by=[...])
```

`scripts/export_jupyterlite.py` is how this site builds it, and handles what you'd also
need in your own:

- mapso isn't on PyPI yet, so the site ships its wheel (`jupyter lite build
  --piplite-wheels`) and `piplite.install("mapso")` finds it there (fsspec, which mapso uses for range reads in
  the browser, is a browser-only dependency of mapso, so it comes along). Its dependencies
  resolve as pip would: Pyodide's builds of the compiled ones, PyPI for the pure-Python
  rest (so the reader's network must reach pypi.org). Once mapso is on PyPI, the wheel
  can go and the install line stays the same.
- The site is built with the JupyterLab widget extensions of anywidget at the version
  mapso pins (0.9), so the frontend matches the anywidget the kernel installs.
- The tile set is range-read over HTTP from the site, as in the [Shiny](shiny.md) app.

## How it behaves

- **Vector tiles by default.** The map asks Python for each tile over the widget's comm
  (binary messages, no HTTP server), exactly as in marimo. `JupyterMap(render="geojson")`
  pushes GeoJSON instead.
- **One widget, shown any number of times.** The widget exists from `JupyterMap()` on:
  sources and layers can be added before or after it is shown, and a second
  `display(m)` is a second live view of the same map. `m.show()` returns that widget.
- **The basemap follows JupyterLab's light/dark theme** (`theme="auto"`, the default);
  pass a style name (`theme="positron"`) to fix it. Controls and tooltips take
  JupyterLab's colours and font.
- **The controls are synced**: their state is the map's filters and layer styles in the
  kernel, so every view of a control (and of the map) shows the same brush or style.

## What was verified

`scripts/check_jupyter.py` runs the example notebook in a real JupyterLab 4 (headless
Chromium) and checks, against what the kernel saw: the map renders with vector tiles; a
pan updates the viewport table and an `on_selection` callback; drawing a polygon fills
the polygon table; a click fills the click table; brushing the time histogram filters the map
(new tiles) and the tables; the layer control
switches circles to a heatmap and changes opacity; a `render="geojson"` map renders and
follows a zoom and a pan.

```bash
uv run --with jupyterlab --with playwright python scripts/check_jupyter.py [screenshot_dir]
```

**Not verified:** VS Code, Jupyter Notebook 7, Colab. VS Code's Jupyter extension
renders anywidgets (including binary comm messages, which the tiles need) and should
work the same way (it loads a widget's JavaScript from the kernel, so no extension
needs installing); its notebook webview carries none of the theme markers the map reads,
so `theme="auto"` likely follows the OS colour scheme rather than VS Code's theme there. Notebook 7 uses JupyterLab's widget manager. Colab needs
`google.colab.output.enable_custom_widget_manager()`.
