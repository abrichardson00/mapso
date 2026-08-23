import marimo

app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo
    import polars as pl
    from pathlib import Path

    from map_package.ui.marimo import MarimoMap

    def data_dir():
        for p in [Path.cwd(), *Path.cwd().parents]:
            if (p / "test_data").is_dir():
                return p / "test_data"
        raise FileNotFoundError("test_data/ not found - run from the repo")

    DATA = data_dir()
    return DATA, MarimoMap, mo, pl


@app.cell
def _(mo):
    mo.md(
        """
        # Australia population — a heavy one (~13M points)

        A stress test: ~13 million population points. `storage="cube_parquet"` aggregates the
        points into a spatial cube and spills it to parquet, so RAM stays bounded and only
        the aggregated, viewport-culled data is ever sent to the browser. **The first build
        reads a ~1 GB CSV and constructs the cube — expect it to take a while.**
        """
    )
    return


@app.cell
def _(DATA, MarimoMap, pl):
    pop = pl.read_csv(DATA / "population_aus_2018-10-01.csv")  # latitude, longitude, population_2015/2020

    m = MarimoMap()
    m.add_data("pop", pop, selected_by=["bounds", "polygon"], storage="cube_parquet")
    # circles size by how many points fell in each aggregated bin, colour by mean 2020 population
    m.add_circle_layer("pop", color="Amethyst", color_by="population_2020", opacity=0.6)
    m
    return (m,)


@app.cell
def _(m):
    # what's aggregated into the current view (a lazy relation; .pl() to materialise)
    m.get_data_in_bounds("pop").pl().head()
    return


if __name__ == "__main__":
    app.run()
