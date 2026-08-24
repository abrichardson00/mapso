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
    m.add_data("quakes", load("california_earthquakes.csv"))
    m.add_heatmap_layer("quakes", colormap="Amethyst", weight_by="Magnitude", size=20)
    mo.vstack([mo.md("### Earthquake density (weighted by magnitude)"), m])
    return


if __name__ == "__main__":
    app.run()
