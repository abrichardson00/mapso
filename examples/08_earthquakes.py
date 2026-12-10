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

    from mapso.ui.marimo import MarimoMap, synced_select

    return MarimoMap, WASM, duckdb, mo, pl, public, synced_select


@app.cell(hide_code=True)
def intro(mo):
    mo.md("""
    # California earthquakes — styling + filtering + selection

    ~64k magnitude 2.5+ events since 1990 from the USGS catalogue, as a cube (aggregates
    when zoomed out). Circles are **sized by
    magnitude** and **coloured by depth**. Drag the time histogram to filter by year,
    draw a polygon (top-right control) or click a quake to pull the matching rows out
    as a dataframe; the summary and charts below follow the selection.

    The histogram and the selection-mode control are mapso's **synced controls**: their
    state lives in the kernel (the map's filter), so a brush dragged here moves the brush
    in every other view of this notebook (another tab, the Studio dashboard) and the
    histogram re-counts itself for the current viewport.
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
    # the map sits in a scrolling page (the notebook, the Studio dashboard): a plain
    # scroll scrolls the page, Ctrl/Cmd + scroll or a trackpad pinch zooms the map
    m = MarimoMap(height=560, bounds=extent, map_options={"cooperativeGestures": True})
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
    m.add_circle_layer("quakes", colormap="Sunset2", color_by="Depth", size=3, size_by="Magnitude", opacity=0.7)
    m.add_filter("quakes", "DateTime")  # range filter on the (bucketed) timestamp
    return m, quakes


@app.cell
def map_view(m):
    m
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
def selection_mode(synced_select):
    # a synced select (not mo.ui.dropdown, whose value stays in the browser that set it):
    # the chosen mode lives in the kernel and shows the same in every view
    mode = synced_select(
        {
            "Viewport": "viewport",
            "Drawn polygons": "polygons",
            "Clicked point": "click",
            "Auto (polygons › click › viewport)": "auto",
        },
        value="viewport",
        label="Selection",
    )
    mode
    return (mode,)


@app.cell
def selection(m, mode, time_filter_chart):
    # re-runs on pan/zoom/draw/click (references m), on the time brush (references the
    # control) and on the mode control. Every getter honours the active time filter.
    time_filtered = time_filter_chart.value is not None  # a brush is applied
    has_polygons = len(m.drawn_polygons) > 0
    has_click = m.new_click is not None
    selection_scope = mode.value
    if selection_scope == "auto":
        selection_scope = "polygons" if has_polygons else ("click" if has_click else "viewport")

    if selection_scope == "polygons":
        rel = m.get_data_in_polygons("quakes")  # exact quakes inside the drawn polygon(s)
    elif selection_scope == "click":
        rel = m.get_clicked_data("quakes")  # quakes within the pick radius of the last click
    else:
        rel = m.get_data_in_bounds("quakes", full_resolution=True)  # exact quakes in view

    selected_quakes = rel.project(
        "DateTime, Latitude, Longitude, Depth, Magnitude, MagType, NbStations, EventID"
    ).pl()
    return selected_quakes, selection_scope, time_filtered


@app.cell
def summary(m, mo, quakes, selected_quakes, selection_scope, time_filtered):
    # JSON-friendly headline numbers for the selection (projected into the Studio view)
    time_filter_range = next(iter(m.filters["quakes"].values()))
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
        "time_filtered": time_filtered,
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
def distributions(pl, quakes, selected_quakes):
    # chart inputs: binned counts for the selection next to the whole dataset, so the
    # view can draw "selected vs all" distributions without touching raw rows.
    def _binned(df: pl.DataFrame, col: str, width: float, name: str) -> pl.DataFrame:
        return (
            df.select(((pl.col(col) / width).floor() * width).round(3).alias(name))
            .group_by(name)
            .len(name="count")
        )

    def _selected_vs_all(col: str, width: float, name: str) -> pl.DataFrame:
        every = _binned(quakes, col, width, name).rename({"count": "all"})
        sel = _binned(selected_quakes, col, width, name).rename({"count": "selected"})
        return (
            every.join(sel, on=name, how="left")
            .with_columns(pl.col("selected").fill_null(0))
            .sort(name)
        )

    magnitude_histogram = _selected_vs_all("Magnitude", 0.2, "magnitude")
    depth_histogram = _selected_vs_all("Depth", 5.0, "depth_km")

    _years_all = quakes.group_by(pl.col("DateTime").dt.year().alias("year")).len(name="all")
    _years_sel = selected_quakes.group_by(pl.col("DateTime").dt.year().alias("year")).len(
        name="selected"
    )
    quakes_per_year = (
        _years_all.join(_years_sel, on="year", how="left")
        .with_columns(pl.col("selected").fill_null(0))
        .sort("year")
    )
    magnitude_histogram
    return


@app.cell
def selected_rows(selected_quakes):
    # the strongest quakes in the selection (a table for the view) and a bounded sample of
    # the selected rows for scatter plots - a polygon or click selection is usually small
    # enough to be shown whole, a viewport selection is capped.
    top_quakes = selected_quakes.sort("Magnitude", descending=True).head(12)
    selected_sample = (
        selected_quakes
        if len(selected_quakes) <= 4000
        else selected_quakes.sample(n=4000, seed=0)
    ).sort("DateTime")
    top_quakes
    return


@app.cell
def debug(m):
    # render-cache debug: per-source regime, what the last view update did and why,
    # the buffered bounds, and world-cache freshness.
    m.debug_summary()
    return


if __name__ == "__main__":
    app.run()
