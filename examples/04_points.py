import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium")


@app.cell
def _():
    import marimo as mo

    from example_data import dataset
    from mapso.ui.marimo import MarimoMap

    return MarimoMap, dataset, mo


@app.cell
def _(mo):
    mo.md("""
    # Point layers — the world's ports

    Every location in [UN/LOCODE](https://unece.org/trade/cefact/unlocode-code-list-country-and-territory)
    with a port function: ~12k points, each flagged with how it connects inland (rail,
    road, airport, pipeline). `data/ports.parquet` is committed with the repo, so this
    notebook needs no download.

    - **Filter** with the controls next to the map: they are mapso's synced filter
      controls, and the bars re-count for the current viewport.
    - **Hover** a point for a tooltip (all columns by default; `tooltip=[...]` picks some).
    - **Pan/zoom** and the table below counts the ports in view; **draw a polygon**
      (top-right control) to pull out the ports inside it.
    """)
    return


@app.cell
def _(MarimoMap, dataset):
    m = MarimoMap(height=520)
    # hand add_data the file: DuckDB reads it straight from disk (nothing in Python memory)
    m.add_data("ports", dataset("ports"), selected_by=["bounds", "polygon"])
    m.add_circle_layer("ports", colormap="Bold", color_by="connections", size=3,
                       size_by="n_modes", opacity=0.8)
    m.add_filter("ports", "connections", filter_type="multiselect")
    m.add_filter("ports", "continent", filter_type="multiselect")
    # a marimo state getter: a cell referencing this global name re-runs on any filter change
    filters_changed = m.filters_changed
    return filters_changed, m


@app.cell
def _(m, mo):
    mo.hstack([mo.vstack(list(m.controls().values())), m], widths=[1, 3])
    return


@app.cell
def _(m, mo):
    # the map's view as (west, south, east, north), following every pan and zoom: an
    # entry in docs/gallery.toml takes it as `bounds` to picture this example in the docs
    mo.md(f"View bounds: `{m.view_bounds}`")
    return


@app.cell
def _(filters_changed, m, mo):
    # re-runs on every pan/zoom (references m) and filter change (references
    # filters_changed). full_resolution=True counts the real ports in view, not the
    # zoomed-out bins drawn on the map, and honours the filters.
    filters_changed()
    _in_view = m.get_data_in_bounds("ports", full_resolution=True)
    _by_country = (
        _in_view.aggregate(
            "country, count(*) AS ports, count(*) FILTER (rail) AS with_rail, "
            "count(*) FILTER (airport) AS with_airport",
            "country",
        )
        .order("ports DESC")
        .limit(10)
        .pl()
    )
    mo.vstack([
        mo.md(f"**{_in_view.count('*').fetchone()[0]:,} ports in view** — top countries:"),
        _by_country,
    ])
    return


@app.cell
def _(m, mo):
    # the polygon selection: exact rows inside every drawn polygon (re-runs on each draw)
    _selected = m.get_data_in_polygons("ports")
    _n = _selected.count("*").fetchone()[0]
    mo.vstack([
        mo.md(f"**{_n:,} ports in the drawn polygon(s)**" if _n else
              "_Draw a polygon on the map (top-right control) to select ports._"),
        _selected.project("locode, name, country, connections, rail, road, airport, status")
        .order("name").limit(50).pl(),
    ])
    return


@app.cell
def _(mo):
    mo.md("""
    ## Text labels

    A text layer over a SQL query: `add_data` also takes a query string, here the ports
    of the Low Countries straight from the parquet file. The circle tooltip is narrowed
    to two columns.
    """)
    return


@app.cell
def _(MarimoMap, dataset):
    LOW_COUNTRIES = (2.5, 50.7, 7.3, 53.6)
    m_text = MarimoMap(height=480, bounds=LOW_COUNTRIES)
    m_text.add_data(
        "ports_nl_be",
        f"SELECT * FROM read_parquet('{dataset('ports')}') WHERE country_code IN ('NL', 'BE')",
        selected_by="bounds",
    )
    m_text.add_circle_layer("ports_nl_be", color="#4e79a7", size=3, tooltip=["name", "connections"])
    m_text.add_text_layer("ports_nl_be", text_by="name", size=11, color="#333333", tooltip=False)
    m_text.add_filter("ports_nl_be", "connections", filter_type="multiselect")
    m_text
    return (m_text,)


@app.cell
def _(m_text):
    m_text.controls()[("ports_nl_be", "connections")]
    return


@app.cell
def _(m_text):
    # the names in view, as a dataframe
    m_text.get_data_in_bounds("ports_nl_be", full_resolution=True).project(
        "name, country_code, connections"
    ).order("name").pl()
    return


@app.cell
def _(m):
    # render debug: what the last view update did, per source
    m.debug_summary()
    return


if __name__ == "__main__":
    app.run()
