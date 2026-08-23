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
        # Point layers — circle & text

        World ports. Just `add_data` + a layer helper — simplification is automatic (the
        default policy only simplifies when the data actually needs it).
        """
    )
    return


@app.cell
def _(MarimoMap, load, mo):
    # CIRCLE - coloured by country
    m_circle = MarimoMap()
    m_circle.add_data("ports", load("ports.csv"))
    m_circle.add_circle_layer("ports", color="Apricot", color_by="COUNTRY", size=4, opacity=0.8)
    mo.vstack([mo.md("### Circle — coloured by country"), m_circle])
    return


@app.cell
def _(MarimoMap, load, mo):
    # TEXT - labels from a column (a small slice, else it's cluttered)
    m_text = MarimoMap()
    m_text.add_data("ports", load("ports.csv", 250))
    m_text.add_circle_layer("ports", color="#888888", size=3)
    m_text.add_text_layer("ports", text_by="PORT_NAME", size=12, color="#000000")
    mo.vstack([mo.md("### Text — port names over faint circles"), m_text])
    return


if __name__ == "__main__":
    app.run()
