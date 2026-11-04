import marimo

__generated_with = "0.24.0"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo
    from pathlib import Path

    from mapso.ui.marimo import MarimoMap

    def data_dir():
        for p in [Path.cwd(), *Path.cwd().parents]:
            if (p / "test_data").is_dir():
                return p / "test_data"
        raise FileNotFoundError("test_data/ not found - run from the repo")

    DATA = data_dir()
    return DATA, MarimoMap, mo


@app.cell
def _(mo):
    mo.md("""
    # Australia population — a heavy one (~13M points)

    A stress test: ~13 million population points. `storage="cube_parquet"` aggregates the
    points into a spatial cube and spills it to parquet, so RAM stays bounded and only
    the aggregated, viewport-culled data is ever sent to the browser. **The first build
    reads a ~1 GB CSV and constructs the cube — expect it to take a while.**
    """)
    return


@app.cell
def _(DATA, MarimoMap):
    # 13M rows (latitude, longitude, population_2015/2020). Pass the PATH, not a dataframe:
    # DuckDB reads the 1 GB CSV straight from disk, so it never sits in Python memory too.
    pop = DATA / "population_aus_2018-10-01.csv"

    m = MarimoMap()
    m.add_data("pop", pop, selected_by=["bounds", "polygon"])
    # circles coloured by mean population (quantile colour scale handles the heavy skew).
    # A custom hover tooltip shows the mean population and how many points the bin aggregates.
    m.add_circle_layer(
        "pop", colormap="Amethyst", color_by="population_2015", opacity=0.6, size_by="population_2015",
        tooltip="Mean population: {{ population_2015 }}<br>Points in bin: {{ n_geoms_aggregated }}",
    )
    m
    return (m,)


@app.cell
def _(m):
    # live preview of the BOUNDS selection: the (aggregated) population bins in the
    # current viewport, first 10 rows as a polars dataframe. Re-runs on every pan/zoom.
    m.get_data_in_bounds("pop").limit(10).pl()
    return


@app.cell
def _(m):
    # live preview of the POLYGON selection (full-resolution): the underlying points in
    # the selected drawn polygon(s), first 10 rows.
    m.get_data_in_selected_polygons("pop").limit(10).pl()
    return


@app.cell
def _(m):
    # render-cache debug: per-source regime, what the last view update did and why,
    # the buffered bounds, and world-cache freshness.
    m.debug_summary()
    return


if __name__ == "__main__":
    app.run()
