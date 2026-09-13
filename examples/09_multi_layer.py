import marimo

app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo
    import polars as pl
    from pathlib import Path

    from mapso.ui.marimo import MarimoMap
    from mapso.simplification import NoSimplification

    def data_dir():
        for p in [Path.cwd(), *Path.cwd().parents]:
            if (p / "test_data").is_dir():
                return p / "test_data"
        raise FileNotFoundError("test_data/ not found - run from the repo")

    DATA = data_dir()

    def load(name, n=None):
        return pl.read_csv(DATA / name, n_rows=n)

    return MarimoMap, NoSimplification, load, mo, pl


@app.cell
def _(mo):
    mo.md(
        """
        # Multiple layers on one map

        Two ways to combine geometry types on a single map.
        """
    )
    return


@app.cell
def _(mo):
    mo.md(
        """
        ## 1. Separate sources, one layer each

        Fields (fill) + pipelines (line) + ports (circle) on the same map. Each source is a
        single geometry type, so each simplifies independently (the default policy). This is
        the way to combine large mixed data - keep each geometry type its own source.
        """
    )
    return


@app.cell
def _(MarimoMap, load):
    m = MarimoMap()
    # fields/pipelines are over the default max_input_vertices (big rendered payloads,
    # which the browser copes with), so opt out of the guard explicitly
    m.add_data("fields", load("fields.csv"), override_big_data_warning=True)
    m.add_data("pipelines", load("pipelines.csv"), override_big_data_warning=True)
    m.add_data("ports", load("ports.csv"), selected_by=["bounds", "polygon"])

    m.add_fill_layer("fields", colormap="Antique", color_by="Field_type_category", opacity=0.5)
    m.add_line_layer("pipelines", color="#e15759", width=1.5, opacity=0.9)
    m.add_circle_layer("ports", color="#4e79a7", size=3, opacity=0.9)
    m
    return (m,)


@app.cell
def _(m):
    # ports were made polygon-selectable above - draw + select a polygon to pull the
    # ports inside it, first 10 rows as a polars dataframe
    m.get_data_in_selected_polygons("ports").limit(10).pl()
    return


@app.cell
def _(m):
    # live preview of the BOUNDS selection: the (aggregated) ports in the current
    # viewport, first 10 rows
    m.get_data_in_bounds("ports").limit(10).pl()
    return


@app.cell
def _(m):
    # render-cache debug (all three sources): regimes, last fetch decisions, buffered
    # bounds, world-cache freshness
    m.debug_summary()
    return


@app.cell
def _(mo):
    mo.md(
        """
        ## 2. One mixed-geometry source, `add_geometry_layer`

        When a single source holds several geometry types, `add_geometry_layer` renders each
        correctly in one call: polygons → fill, lines → line, points → circles. The line
        sublayer also draws polygon outlines, so `width` is consistent for line features and
        polygon borders.

        This is rendered at full resolution (`NoSimplification`): aggregating a *mixed*
        source would union unlike geometries into geometry-collections, so keep such sources
        modest, or split by type as in section 1 for large data.
        """
    )
    return


@app.cell
def _(MarimoMap, NoSimplification, load, pl):
    mixed = pl.concat(
        [
            load("ports.csv", 400).select(["geom"]).with_columns(kind=pl.lit("port")),
            load("pipelines.csv", 1500).select(["geom"]).with_columns(kind=pl.lit("pipeline")),
            load("fields.csv", 1500).select(["geom"]).with_columns(kind=pl.lit("field")),
        ],
        how="vertical",
    )

    m_geo = MarimoMap()
    m_geo.add_data("mixed", mixed, simplification=NoSimplification())
    m_geo.add_geometry_layer("mixed", colormap="Archambault", color_by="kind",
                             width=1.5, size=3, opacity=0.6)
    m_geo
    return


if __name__ == "__main__":
    app.run()
