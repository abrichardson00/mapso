import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo

    from example_data import dataset
    from mapso.ui.marimo import MarimoMap

    return MarimoMap, dataset, mo


@app.cell
def _(mo):
    mo.md("""
    # Australia's population — 13 million points

    Meta's [high-resolution population density](https://data.humdata.org/dataset/australia-high-resolution-population-density-maps-demographic-estimates)
    estimate for Australia: one point per ~30 m grid cell with people in it, **13.3
    million** points. The first run downloads the grid (~90 MB zip, CC BY 4.0) to
    `data/large/` and builds the pyramid (seconds).

    Zoomed out, each circle is a bin of cells: its colour and size are the bin's mean
    population per cell, and its tooltip says how many cells it holds. Brush the
    `population_2020` histogram to keep only the denser cells.

    Draw a polygon to **count the people inside it**: an exact sum over the cells in
    the polygon, however many millions that is.
    """)
    return


@app.cell
def _(MarimoMap, dataset):
    AUSTRALIA = (112.0, -44.0, 154.0, -10.0)
    m = MarimoMap(height=600, bounds=AUSTRALIA)
    # pass the PATH: DuckDB reads the file from disk, so it never sits in Python memory
    m.add_data("pop", dataset("population"), selected_by=["bounds", "polygon"],
               persist_parquet_files=True)
    # quantile colour scale: handles the heavy skew (most cells hold a few people)
    m.add_circle_layer(
        "pop", colormap="Starfish", color_by="population_2020", opacity=0.6,
        size_by="population_2020",
        tooltip="Mean people per cell: {{ population_2020 }}<br>Cells in bin: {{ n_geoms_aggregated }}",
    )
    m.add_filter("pop", "population_2020", filter_type="range")
    filters_changed = m.filters_changed
    return filters_changed, m


@app.cell
def _(m, mo):
    mo.vstack([m.controls()[("pop", "population_2020")], m])
    return


@app.cell
def _(filters_changed, m, mo):
    # people in view: an exact sum over every cell in the viewport (and in the brushed
    # population range). Re-runs on every pan/zoom and filter change.
    filters_changed()
    _cells, _people_2015, _people_2020 = m.get_data_in_bounds("pop", full_resolution=True).aggregate(
        "count(*), sum(population_2015), sum(population_2020)"
    ).fetchone()
    mo.md(
        f"**{(_people_2020 or 0):,.0f} people** in view (2020 estimate) across {_cells:,} cells"
        + (f" · {(_people_2020 - _people_2015) / _people_2015:+.1%} since 2015" if _people_2015 else "")
    )
    return


@app.cell
def _(m, mo):
    # one row per drawn polygon: the people inside it
    _rows = [
        m.get_data_in_polygon("pop", _pid).aggregate(
            f"'{_pid}' AS polygon, count(*) AS cells, round(sum(population_2020)) AS people_2020"
        ).pl()
        for _pid in m.drawn_polygons
    ]
    mo.vstack(_rows) if _rows else mo.md("_Draw a polygon on the map to count the people inside it._")
    return


@app.cell
def _(m):
    # render debug: what the last view update did and why
    m.debug_summary()
    return


if __name__ == "__main__":
    app.run()
