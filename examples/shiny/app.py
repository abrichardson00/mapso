"""
mapso in Shiny for Python, running entirely in the browser (shinylive / Pyodide).

The earthquake explorer, also exported as a static page by
scripts/export_shinylive.py (part of the docs build): there is no server, the reader's
browser runs Shiny, DuckDB and mapso. Pyodide's DuckDB has no spatial extension to build
a pyramid with, so the app reads the tile set the export built (Map.export_tiles) from
the site, with HTTP range requests: a viewport fetches only the row groups it needs.

Run it natively (builds the tiles from the committed catalogue instead):

    uv run --extra shiny shiny run examples/shiny/app.py

In the docs it runs at examples/shiny.md (scripts/export_shinylive.py); natively,
scripts/check_shiny.py drives it in a browser, scripts/check_shinylive.py the export.
"""

import sys
from pathlib import Path

from shiny import App, render, ui
from shinywidgets import output_widget, render_widget

from mapso.ui.shiny import ShinyMap

WASM = sys.platform == "emscripten"
# the catalogue's extent: open on California, not on the whole globe
EXTENT = (-125.0, 32.0, -114.0, 42.1)
COLUMNS = "DateTime, Place, Magnitude, Depth, MagType"


def tiles_url() -> str:
    """The tile set's URL. The app runs in shinylive's worker ({site}/shinylive/
    pyodide-worker.js) and the export puts the tiles next to the app's page, in
    {site}/{app}/tiles/quakes/, so it is resolved against the worker's own URL."""
    import js

    return str(js.URL.new("../earthquakes/tiles/quakes", js.location.href).href)


app_ui = ui.page_sidebar(
    ui.sidebar(
        ui.h6("Time"),
        output_widget("time", fill=False, fillable=False),
        ui.h6("Magnitude"),
        output_widget("magnitude", fill=False, fillable=False),
        ui.h6("Select by"),
        output_widget("mode", fill=False, fillable=False),
        ui.h6("Layer"),
        output_widget("layers", fill=False, fillable=False),
        width=320,
    ),
    # mapso's controls take their accent from the host page (they default to blue)
    ui.head_content(ui.tags.style(":root { --mapso-control-accent: #2c877e; }")),
    ui.card(output_widget("map", height="460px"), full_screen=True),
    ui.card(
        ui.card_header(ui.output_text("summary")),
        ui.output_data_frame("quakes"),
    ),
    title="mapso + Shiny: earthquakes",
    fillable=False,
)


def server(input, output, session):
    # one map per session, built in the server function: shinywidgets opens a widget's
    # comm in the session that constructs it
    m = ShinyMap(height=460, bounds=EXTENT)
    if WASM:
        m.add_tiles("quakes", tiles_url(), selected_by=["bounds", "polygon", "click"])
    else:
        catalogue = Path(__file__).parents[2] / "data" / "california_earthquakes.parquet"
        m.add_data("quakes", str(catalogue), selected_by=["bounds", "polygon", "click"])
    m.add_circle_layer(
        "quakes", colormap=["#adb8b7", "#2c877e"], color_by="Depth", size=2,
        size_by="Magnitude", opacity=0.4,
        tooltip=["Place", "DateTime", "Magnitude", "Depth", "n_geoms_aggregated"],
    )
    _time = m.add_filter("quakes", "DateTime")  # a range filter on the (bucketed) timestamp
    _magnitude = m.add_filter("quakes", "Magnitude", filter_type="range")  # a histogram

    # the controls are anywidgets too: build them here, not in a render function (which
    # would close them when it re-runs). Their state IS the map's.
    # one histogram per filter; each brush filters the map, and each re-counts its bars
    # for the viewport and the OTHER filter (crossfilter)
    time_control = m.controls()[("quakes", "DateTime")]
    magnitude_control = m.controls()[("quakes", "Magnitude")]
    mode_control = m.selection_mode_control("quakes", value="viewport", label="")
    layer_control = m.layer_control()

    @render_widget
    def map():
        return m.widget

    @render_widget
    def time():
        return time_control

    @render_widget
    def magnitude():
        return magnitude_control

    @render_widget
    def mode():
        return mode_control

    @render_widget
    def layers():
        return layer_control

    # re-runs on map interactions, filter changes and selection-mode changes
    selection = m.selection_calc("quakes", mode=mode_control)

    @render.text
    def summary():
        n = selection().count("*").fetchone()[0]
        return f"{n:,} earthquakes selected ({mode_control.value})"

    @render.data_frame
    def quakes():
        rel = selection().project(COLUMNS).order("Magnitude DESC").limit(500)
        return render.DataGrid(rel.df(), height="340px")


app = App(app_ui, server)
