import marimo

__generated_with = "0.24.0"
app = marimo.App(width="medium", sql_output="polars")


@app.cell
def _():
    import marimo as mo
    import polars as pl
    from mapso.ui.marimo import MarimoMap, filter_options, layer_options
    from mapso.logs import configure_logging
    from mapso.simplification.policies import NoSimplification

    configure_logging('INFO')
    return MarimoMap, filter_options, mo, pl


@app.cell
def _(pl):
    pl.read_csv('test_data/ais_data.csv').sample(100)
    return


@app.cell
def _(MarimoMap, filter_options, pl):
    m = MarimoMap(globe=False)
    m.add_data(
        "ais", 
        pl.read_csv('test_data/ais_data.csv').sample(80000).rename({'event_linestring' : 'geom'}), 
        # simplification=NoSimplification(),
        partitions=['event_date_end'],
        selected_by=["bounds", "polygon", "click"], 
        persist_parquet_files=True)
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
