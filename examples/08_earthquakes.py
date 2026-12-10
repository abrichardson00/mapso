# /// script
# requires-python = ">=3.10,<3.15"
#
# [tool.marimo-studio]
# default = "dashboard"
#
# [tool.marimo-studio.cells]
# ///

import marimo

__generated_with = "0.25.2"
app = marimo.App(width="full", app_title="California earthquakes")


@app.cell
async def imports():
    import sys

    import marimo as mo

    # In the browser (Pyodide: the docs site's demo, scripts/build_docs.py) this notebook
    # reads a tile set built ahead of time instead of building one (see build_map).
    WASM = sys.platform == "emscripten"
    # Where this notebook's public/ folder (the mapso wheel, the tile set, the raw
    # catalogue) is served from in the browser. A plain WASM export
    # (`marimo export html-wasm`) serves it next to the page, and notebook_location() is
    # the page's URL. A marimo-studio WASM view runs the notebook in a worker started from
    # a data: URL, so notebook_location() is that data: URL: scripts/export_wasm_demo.py
    # writes the absolute URL here when it exports the Studio view.
    PUBLIC_URL = None
    public = PUBLIC_URL or str(mo.notebook_location() / "public")
    if WASM:
        if public.startswith("data:"):
            raise RuntimeError(
                "this notebook can't find its public/ folder: set PUBLIC_URL to the URL it "
                "is served at (scripts/export_wasm_demo.py does, for the Studio view)"
            )
        # mapso is not on PyPI: its wheel is served from public/. Installed without its
        # dependency list (marimo-studio[deno] and friends have no Pyodide build), so the
        # runtime dependencies are listed here.
        import micropip

        await micropip.install([
            "duckdb", "polars", "pyarrow", "shapely", "numpy", "pandas", "matplotlib",
            "geopandas", "traitlets", "anywidget==0.9.19", "maplibre==0.3.5", "pypalettes",
        ])
        await micropip.install(f"{public}/duckdb_tile_server-0.1.0-py3-none-any.whl", deps=False)

    import duckdb
    import polars as pl

    from mapso.ui.marimo import MarimoMap

    return MarimoMap, WASM, duckdb, mo, pl, public


@app.cell(hide_code=True)
def intro(mo):
    mo.md("""
    # California earthquakes — styling + filtering + selection

    ~64k magnitude 2.5+ events since 1990 from the USGS catalogue, as a cube (aggregates
    when zoomed out). Circles are **sized by
    magnitude** and **coloured by depth**. Drag the time or magnitude histogram to
    filter, draw a polygon (top-left control) or click a quake to select the matching
    rows; the summary below follows the selection.

    Restyle the map in the **layer control**: draw the quakes as circles, a density
    heatmap or labels, colour them by another column or pick one colour, change the
    palette (or blend two colours of your own) or resize them. The basemap follows the page's light/dark theme.

    The histograms, the layer control and the selection-mode control are mapso's
    **synced controls**: their state lives in the kernel (the map's filters, the layers'
    style), so a brush dragged or a colour picked here shows in every other view of this
    notebook (another tab, the Studio dashboard), and each histogram re-counts itself
    for the current viewport and the other filter (crossfilter).
    """)
    return


@app.cell
async def build_map(MarimoMap, WASM, duckdb, public):
    if WASM:
        # the raw catalogue, fetched into Pyodide's filesystem (its DuckDB has no httpfs)
        from pyodide.http import pyfetch

        source = "/tmp/earthquakes.parquet"
        with open(source, "wb") as _f:
            _f.write(await (await pyfetch(f"{public}/earthquakes.parquet")).bytes())
    else:
        # the map reads the parquet file straight from disk (committed with the repo)
        from example_data import dataset

        source = dataset("earthquakes")
    # the dashboard compares the selection with the WHOLE catalogue, so it also wants that
    # as a (small, 64k-row) frame - read by DuckDB too, which also gives the opening extent
    quakes = duckdb.sql(f"SELECT * FROM read_parquet('{source}')").pl()
    extent = (  # (min_lon, min_lat, max_lon, max_lat): open on the catalogue, not the globe
        quakes["Longitude"].min(),
        quakes["Latitude"].min(),
        quakes["Longitude"].max(),
        quakes["Latitude"].max(),
    )
    # the basemap, hover tooltips and controls follow the page's theme on their own:
    # light/dark, and the colours and font of the notebook or of a Studio view
    # (the Studio view sets the map's height in its own CSS: --mapso-map-height)
    m = MarimoMap(height=560, bounds=extent)
    if WASM:
        # no spatial extension in Pyodide to build a pyramid with: read the one
        # scripts/export_wasm_demo.py built from the same file (Map.export_tiles).
        # Polygon and click selections run on shapely there, so every mode below works.
        m.add_tiles("quakes", f"{public}/tiles/quakes", selected_by=["bounds", "polygon", "click"])
    else:
        m.add_data(
            "quakes",
            source,
            selected_by=["bounds", "polygon", "click"],
        )
    m.add_circle_layer(
        "quakes", colormap=["#adb8b7", "#2c877e"], color_by="Depth", size=2, size_by="Magnitude", opacity=0.2,
        tooltip=["Place", "DateTime", "Magnitude", "Depth", "MagType", "n_geoms_aggregated"],
    )
    m.add_filter("quakes", "DateTime")  # range filter on the (bucketed) timestamp
    m.add_filter("quakes", "Magnitude", filter_type="range")  # a histogram, not a value list
    return m, quakes


@app.cell
def map_view(m):
    m
    return


@app.cell(hide_code=True)
def controls_intro(mo):
    mo.md("""
    ## Controls

    Each control below is a widget whose state lives **in the kernel**, on the map: a
    histogram's brush IS the map's filter on that column, the layer control IS the
    layers' style. So a change made anywhere (here, another tab, the Studio dashboard)
    shows everywhere, and any cell that references a control re-runs when it changes.
    """)
    return


@app.cell
def time_filter(m):
    # one synced control per filter: a brushable histogram for the DateTime range. Its
    # state IS the map's filter, so the brush shows the same in every view and a cell
    # that references `time_filter_chart` re-runs on every brush, wherever it happened.
    controls = m.controls()
    time_filter_chart = controls[("quakes", "DateTime")]
    time_filter_chart
    return (time_filter_chart,)


@app.cell
def magnitude_filter(m):
    # the same for Magnitude. The two histograms crossfilter: each counts the quakes the
    # OTHER filter (and the viewport) keeps, so brushing one reshapes the other.
    magnitude_filter_chart = m.controls()[("quakes", "Magnitude")]
    magnitude_filter_chart
    return (magnitude_filter_chart,)


@app.cell
def layer_style(m):
    # the layer's style as a synced control: its type (circles, heatmap, labels -
    # m.set_layer_type, swapped in place without rebuilding the map), colour (a column +
    # palette, or one colour), size, opacity and visibility. Like the filters, its state
    # lives in the kernel, so a change in any view restyles the map - and moves the
    # control - in every view.
    layer_editor = m.layer_control()
    layer_editor
    return


@app.cell
def selection_mode(m):
    # how the reader picks quakes: the modes the source's selected_by allows (the
    # viewport, drawn polygons, the clicked point). A synced control, so the chosen mode
    # lives in the kernel and shows the same in every view.
    mode = m.selection_mode_control("quakes", value="viewport", label="Select by")
    mode
    return (mode,)


@app.cell(hide_code=True)
def selection_intro(mo):
    mo.md("""
    ## From the map to a dataframe

    This is where the interactivity is scripted. The `selection` cell asks the map for
    the quakes the reader picked out - in view, inside drawn polygons, or at the last
    click - as a polars dataframe. marimo re-runs it whenever anything it references
    changes:

    | the reader...                         | re-runs `selection` because it references |
    | ------------------------------------- | ----------------------------------------- |
    | pans, zooms, draws, clicks the map    | `m` (the map is a reactive marimo element) |
    | brushes a histogram                   | `time_filter_chart`, `magnitude_filter_chart` |
    | picks another selection mode          | `mode`                                     |

    Every cell after it uses `selected_quakes`, so the summary and the chart inputs
    follow along. They are plain Python: nothing in them knows about the map.
    """)
    return


@app.cell
def selection(m, magnitude_filter_chart, mode, time_filter_chart):
    # The mode the reader picked: 'viewport', 'polygons' or 'click'.
    selection_scope = m.selection_scope("quakes", mode.value)

    # The quakes in that selection, as a LAZY DuckDB relation: nothing is read until
    # .pl() below. Every raw quake, not the map's aggregated bins (right for drawing,
    # wrong for a per-magnitude breakdown), with the map's filters applied - so the
    # brushes narrow every selection.
    rel = m.get_selection("quakes", selection_scope)

    selected_quakes = rel.project(
        "DateTime, Latitude, Longitude, Depth, Magnitude, MagType, NbStations, EventID"
    ).pl()
    # is a brush applied? (a control's value is None while it has no brush)
    filtered = any(c.value is not None for c in (time_filter_chart, magnitude_filter_chart))
    return filtered, selected_quakes, selection_scope


@app.cell
def summary(filtered, m, mo, quakes, selected_quakes, selection_scope):
    # The headline numbers for the selection. `selection_summary` is a plain dict, so the
    # Studio view can read it as JSON (its KPI cards); here it shows as one line.
    time_filter_range = next(f for f in m.filters["quakes"].values() if f.column == "DateTime")
    n = len(selected_quakes)
    strongest = (
        selected_quakes.sort("Magnitude", descending=True).head(1).to_dicts()[0] if n else None
    )
    selection_summary = {
        "scope": selection_scope,
        "polygons": len(m.drawn_polygons),
        "count": n,
        "total": len(quakes),
        "share": (n / len(quakes)) if len(quakes) else 0.0,
        "max_magnitude": float(selected_quakes["Magnitude"].max()) if n else None,
        "mean_magnitude": float(selected_quakes["Magnitude"].mean()) if n else None,
        "mean_depth_km": float(selected_quakes["Depth"].mean()) if n else None,
        "first": selected_quakes["DateTime"].min().isoformat() if n else None,
        "last": selected_quakes["DateTime"].max().isoformat() if n else None,
        "filtered": filtered,
        "filter_from": str(time_filter_range.range_lower),
        "filter_to": str(time_filter_range.range_upper),
        "strongest": None
        if strongest is None
        else {
            "magnitude": float(strongest["Magnitude"]),
            "depth_km": float(strongest["Depth"]),
            "when": strongest["DateTime"].isoformat(),
            "lat": float(strongest["Latitude"]),
            "lon": float(strongest["Longitude"]),
            "event_id": strongest["EventID"],
        },
    }
    mo.md(
        f"**{n:,}** of {len(quakes):,} quakes in the **{selection_scope}** selection"
        + (f" · max magnitude **{selection_summary['max_magnitude']:.1f}**" if n else "")
    )
    return


@app.cell
def debug(m):
    # render-cache debug: per-source regime, what the last view update did and why,
    # the buffered bounds, and world-cache freshness.
    m.debug_summary()
    return


if __name__ == "__main__":
    app.run()
