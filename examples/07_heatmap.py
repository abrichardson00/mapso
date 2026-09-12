import marimo

app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo
    import polars as pl
    from pathlib import Path

    from mapso.ui.marimo import MarimoMap

    def data_dir():
        for p in [Path.cwd(), *Path.cwd().parents]:
            if (p / "test_data").is_dir():
                return p / "test_data"
        raise FileNotFoundError("test_data/ not found - run from the repo")

    DATA = data_dir()

    def load(name, n=None):
        return pl.read_csv(DATA / name, n_rows=n)

    return MarimoMap, load, mo


@app.cell
def _(mo):
    mo.md(
        """
        # Heatmap layer — earthquake density

        ~55k California earthquakes, weighted by magnitude.
        """
    )
    return


@app.cell
def _(MarimoMap, load, mo):
    m = MarimoMap()
    m.add_data("quakes", load("california_earthquakes.csv"), selected_by=["bounds", "polygon"])
    m.add_heatmap_layer("quakes", colormap="Amethyst", weight_by="Magnitude", size=20)
    mo.vstack([mo.md("### Earthquake density (weighted by magnitude)"), m])
    return (m,)


@app.cell
def _(m):
    # live preview of the BOUNDS selection: the (aggregated) quakes in the current
    # viewport, first 10 rows as a polars dataframe. Re-runs on every pan/zoom.
    m.get_data_in_bounds("quakes").limit(10).pl()
    return


@app.cell
def _(m):
    # live preview of the POLYGON selection (full-resolution): draw + select a polygon
    # (top-right control) to pull the underlying quakes inside it, first 10 rows.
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
