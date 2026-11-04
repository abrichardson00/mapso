import marimo

__generated_with = "0.25.2"
app = marimo.App(width="medium", sql_output="polars")


@app.cell
def _():
    import duckdb
    import marimo as mo
    from mapso.ui.marimo import MarimoMap, filter_options, layer_options
    from mapso.logs import configure_logging
    from mapso.simplification.policies import NoSimplification

    from pathlib import Path

    configure_logging('INFO')

    def data_dir():
        for p in [Path.cwd(), *Path.cwd().parents]:
            if (p / "test_data").is_dir():
                return p / "test_data"
        raise FileNotFoundError("test_data/ not found - run from the repo")

    AIS_CSV = data_dir() / "ais_data.csv"
    return AIS_CSV, MarimoMap, duckdb, filter_options, mo


@app.cell
def _(AIS_CSV, duckdb):
    # a peek at the raw rows: DuckDB streams the 1 GB CSV instead of loading it into a frame
    duckdb.sql(f"SELECT * FROM read_csv('{AIS_CSV}') LIMIT 100").pl()
    return


@app.cell
def _(AIS_CSV, MarimoMap, filter_options):
    m = MarimoMap(globe=False)
    m.add_data(
        "ais",
        f"SELECT * FROM read_csv('{AIS_CSV}')  LIMIT 160000",
        geometry="event_linestring",
        # simplification=NoSimplification(),
        partitions=['event_date_end'],
        selected_by=["bounds", "polygon", "click"], 
        persist_parquet_files=True, 
        override_big_data_warning=True
    )
    m.add_line_layer("ais", colormap="Archambault", color_by="vessel_type_detail_level_2", width=1, opacity=0.6)
    m.add_filter('ais', 'event_date_end', filter_type='range')

    filters, filters_changed = filter_options(m)
    return filters, m


@app.cell
def _(filters):
    filters
    return


@app.cell
def _(m, mo):
    mo.vstack([mo.md("### AIS — coloured by vessel type"), m])
    return


@app.cell
def _(m):
    m.debug_summary()
    return


@app.cell
def _(m):
    m.get_data_in_selected_polygons('ais').limit(5)
    return


@app.cell
def _(m):
    m.get_data_in_bounds('ais').limit(5)
    return


@app.cell
def _(m):
    m.get_data_in_polygons('ais').limit(5)
    return


@app.cell
def _(m):
    # re-runs on every map click: the data at the cursor, nearest first
    # if m.new_click is None:
    #     return mo.md("Click anywhere on the map to fetch the data row(s) at the cursor.")
    m.get_clicked_data('ais').limit(5)
    return


if __name__ == "__main__":
    app.run()
