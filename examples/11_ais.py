import marimo

__generated_with = "0.24.0"
app = marimo.App(width="medium", sql_output="polars")


@app.cell
def _():
    import marimo as mo
    import polars as pl
    from mapso.ui.marimo import MarimoMap
    from mapso.logs import configure_logging

    configure_logging('INFO')
    return MarimoMap, mo, pl


@app.cell
def _(MarimoMap, pl):
    m = MarimoMap()
    m.add_data("ais", pl.read_csv('test_data/ais_data.csv').head(50000).rename({'event_linestring' : 'geom'}), selected_by=["bounds", "polygon"], persist_parquet_files=True)
    return (m,)


@app.cell
def _(m):
    print('adding line layer')
    m.add_line_layer("ais", colormap="Archambault", color_by="vessel_type_detail_level_2", width=1, opacity=0.6)
    print('line layer added')

    m.layers
    return


@app.cell
def _(m):
    m.add_filter('ais', 'event_date_end', filter_type='range')
    m.filters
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
    m.get_data_in_bounds('ais').limit(5)
    return


@app.cell
def _(m):
    m.get_data_in_polygons('ais').limit(5)
    return


if __name__ == "__main__":
    app.run()
