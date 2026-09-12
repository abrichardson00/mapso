import marimo

app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo
    import polars as pl
    from pathlib import Path

    from mapso.ui.marimo import MarimoMap, filter_options

    def data_dir():
        for p in [Path.cwd(), *Path.cwd().parents]:
            if (p / "test_data").is_dir():
                return p / "test_data"
        raise FileNotFoundError("test_data/ not found - run from the repo")

    DATA = data_dir()
    return DATA, MarimoMap, filter_options, mo, pl


@app.cell
def _(mo):
    mo.md(
        """
        # California earthquakes — styling + filtering + selection

        ~55k earthquakes as a cube (aggregates when zoomed out). Circles are **sized by
        magnitude** and **coloured by depth**. Drag the time histogram to filter by year,
        draw a polygon (top-right control) to pull the quakes inside it out as a dataframe.
        """
    )
    return


@app.cell
def _(DATA, MarimoMap, pl):
    quakes = pl.read_csv(DATA / "california_earthquakes.csv")

    m = MarimoMap()
    m.add_data(
        "quakes",
        quakes,
        selected_by=["bounds", "polygon"],
        storage="cube",
        # DateTime is 'yyyy/mm/dd hh:mm:ss.ff' (not ISO), so give the format explicitly
        parse_dates={"DateTime": "%Y/%m/%d %H:%M:%S.%f"},
    )
    m.add_circle_layer("quakes", colormap="Anemone", color_by="Depth", size=3, size_by="Magnitude", opacity=0.7)
    m.add_filter("quakes", "DateTime")  # range filter on the (bucketed) timestamp
    return (m, quakes)


@app.cell
def _(filter_options, m):
    filters, filters_changed = filter_options(m)
    return filters, filters_changed


@app.cell
def _(filters, m, mo):
    mo.hstack([filters, m], widths=[1, 2])
    return


@app.cell
def _(filters_changed, m, mo):
    # re-runs on pan/zoom/draw (references m) and on the time filter (filters_changed())
    filters_changed()
    sel = m.get_data_in_polygons("quakes").pl()  # exact underlying quakes in the drawn polygon(s)
    if len(sel):
        summary = f"**{len(sel)}** quakes in selection · max magnitude **{sel['Magnitude'].max():.1f}**"
    else:
        summary = "_Draw a polygon to select earthquakes._"
    mo.md(summary)
    return


@app.cell
def _(m):
    # live preview of the BOUNDS selection: the (aggregated) quakes in the current
    # viewport, first 10 rows as a polars dataframe. Re-runs on every pan/zoom.
    m.get_data_in_bounds("quakes").limit(10).pl()
    return


@app.cell
def _(m):
    # live preview of the POLYGON selection (full-resolution): the exact quakes in the
    # selected drawn polygon(s), first 10 rows.
    m.get_data_in_selected_polygons("quakes").limit(10).pl()
    return


@app.cell
def _(m):
    # render-cache debug: per-source regime, what the last view update did and why,
    # the buffered bounds, and world-cache freshness.
    m.debug_summary()
    return


if __name__ == "__main__":
    app.run()
