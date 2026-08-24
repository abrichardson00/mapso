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
    # Polygon layers — fill & fill-extrusion

    ~37k oil & gas fields (~3M vertices). Simplification is automatic; the polygons are
    coarsened for zoomed-out views and shown in full when you zoom in.
    """)
    return


@app.cell
def _(MarimoMap, load, mo):
    # FILL - coloured by category
    m_fill = MarimoMap()
    m_fill.add_data("fields", load("fields.csv"))  # 'auto' -> parquet for polygon geometry
    m_fill.add_fill_layer("fields", colormap="Antique", color_by="Field_type_category", opacity=0.6)
    mo.vstack([mo.md("### Fill — coloured by category"), m_fill])
    return


@app.cell
def _(MarimoMap, load, mo):
    # FILL EXTRUSION - the same polygons as 3D blocks (tilt: ctrl / right-drag)
    m_extr = MarimoMap()
    m_extr.add_data("fields", load("fields.csv"))  # 'auto' -> parquet for polygon geometry
    m_extr.add_fill_extrusion_layer("fields", colormap="Antique", color_by="Field_type_category",
                                    height=40000, opacity=0.85)
    mo.vstack([mo.md("### Fill extrusion — 3D blocks (tilt the map to see height)"), m_extr])
    return


if __name__ == "__main__":
    app.run()
