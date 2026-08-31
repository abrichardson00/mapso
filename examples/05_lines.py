import marimo

__generated_with = "0.24.0"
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
    mo.md("""
    # Line layer — pipelines

    ~27k pipelines (~5M vertices). The default simplification detects the geometry
    complexity and pre-simplifies the lines for zoomed-out views, so the whole set
    renders without choking; zoom in for full detail.
    """)
    return


@app.cell
def _(MarimoMap, load):
    m = MarimoMap()
    m.add_data("pipelines", load("pipelines.csv"))  # 'auto' -> parquet for line geometry
    m.add_line_layer("pipelines", colormap="Archambault", color_by="Product", width=2, opacity=0.6)
    return (m,)


@app.cell
def _(m, mo):
    mo.vstack([mo.md("### Pipelines — coloured by product"), m])
    return


if __name__ == "__main__":
    app.run()
