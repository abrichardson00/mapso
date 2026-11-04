import marimo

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
    mo.md(
        """
        # Point layers — circle & text

        World ports. Just `add_data` + a layer helper — simplification is automatic (the
        default policy only simplifies when the data actually needs it).

        **Hover any feature for a tooltip.** It's on by default and shows the data columns
        plus the aggregated feature count; pass `tooltip=[...]` to pick columns,
        `tooltip="..."` for a custom template, or `tooltip=False` to turn it off.
        """
    )
    return


@app.cell
def _(MarimoMap, load, mo):
    # CIRCLE - coloured by country. Hover a point: the default tooltip lists every data
    # column + the feature count (aggregated when zoomed out).
    m_circle = MarimoMap()
    m_circle.add_data("ports", load("ports.csv"), selected_by=["bounds", "polygon"])
    m_circle.add_circle_layer("ports", colormap="Apricot", color_by="COUNTRY", size=4, opacity=0.8)
    mo.vstack([mo.md("### Circle — coloured by country (hover for the default tooltip)"), m_circle])
    return (m_circle,)


@app.cell
def _(m_circle):
    # live preview of the BOUNDS selection: the (aggregated) ports in the current
    # viewport, first 10 rows as a polars dataframe. Re-runs on every pan/zoom.
    m_circle.get_data_in_bounds("ports").limit(10).pl()
    return


@app.cell
def _(m_circle):
    # live preview of the POLYGON selection (full-resolution): draw + select a polygon
    # (top-right control) to pull the underlying ports inside it, first 10 rows.
    m_circle.get_data_in_selected_polygons("ports").limit(10).pl()
    return


@app.cell
def _(m_circle):
    # render-cache debug: per-source regime, what the last view update did and why,
    # the buffered bounds, and world-cache freshness.
    m_circle.debug_summary()
    return


@app.cell
def _(MarimoMap, load, mo):
    # TEXT - labels from a column (a small slice, else it's cluttered). Here the circle
    # tooltip is narrowed to just two columns.
    m_text = MarimoMap()
    m_text.add_data("ports", load("ports.csv", 250))
    m_text.add_circle_layer("ports", color="#888888", size=3, tooltip=["PORT_NAME", "COUNTRY"])
    m_text.add_text_layer("ports", text_by="PORT_NAME", size=12, color="#000000", tooltip=False)
    mo.vstack([mo.md("### Text — port names; circle tooltip limited to name + country"), m_text])
    return (m_text,)


@app.cell
def _(m_text):
    # render-cache debug for this (small, no-simplification) map
    m_text.debug_summary()
    return


if __name__ == "__main__":
    app.run()
