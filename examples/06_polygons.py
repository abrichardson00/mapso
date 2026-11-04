import marimo

__generated_with = "0.24.0"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo
    from pathlib import Path

    from mapso.ui.marimo import MarimoMap
    from mapso.simplification.policies import NoSimplification

    def data_dir():
        for p in [Path.cwd(), *Path.cwd().parents]:
            if (p / "test_data").is_dir():
                return p / "test_data"
        raise FileNotFoundError("test_data/ not found - run from the repo")

    DATA = data_dir()

    def load(name, n=None):
        # hand add_data the file itself (or a query over it), not a dataframe: DuckDB reads
        # it straight from disk, so nothing is held in Python memory. With n, a LIMIT
        # query reads only the first n rows.
        if n is None:
            return DATA / name
        # (max_line_size: WKT geometry lines can exceed DuckDB's 2 MB CSV default; mapso
        # raises it itself when handed a path, but this query is read as written)
        return f"SELECT * FROM read_csv('{DATA / name}', max_line_size=16000000, buffer_size=32000000) LIMIT {n}"

    return MarimoMap, load, mo


@app.cell
def _(mo):
    mo.md("""
    # Polygon layer — fill

    ~37k oil & gas fields (~3M vertices). Simplification is automatic; the polygons are
    coarsened for zoomed-out views and shown in full when you zoom in.
    """)
    return


@app.cell
def _(MarimoMap, load, mo):
    # FILL - coloured by category
    m_fill = MarimoMap()
    m_fill.add_data(
        "fields", 
        load("fields.csv"), 
        selected_by=["bounds", "polygon"],
        # simplification=NoSimplification(),
        override_big_data_warning=True)
    m_fill.add_fill_layer("fields", colormap="Antique", color_by="Field_type_category", opacity=0.6)
    mo.vstack([mo.md("### Fill — coloured by category"), m_fill])
    return (m_fill,)


@app.cell
def _(m_fill):
    # live preview of the BOUNDS selection: the (aggregated) fields in the current
    # viewport, first 10 rows as a polars dataframe. Re-runs on every pan/zoom.
    m_fill.get_data_in_bounds("fields").limit(10).pl()
    return


@app.cell
def _(m_fill):
    # live preview of the POLYGON selection (full-resolution): draw + select a polygon
    # (top-right control) to pull the underlying fields inside it, first 10 rows.
    m_fill.get_data_in_selected_polygons("fields").limit(10).pl()
    return


@app.cell
def _(m_fill):
    # render-cache debug: per-source regime, what the last view update did and why,
    # the buffered bounds, and world-cache freshness.
    m_fill.debug_summary()
    return


if __name__ == "__main__":
    app.run()
