import marimo

__generated_with = "0.18.4"
app = marimo.App(width="medium", css_file="", sql_output="polars")


@app.cell
def _():
    import marimo as mo
    from map_widget.map_widget import MapWidget
    import polars as pl
    import numpy as np
    return MapWidget, mo, pl


@app.cell
def _():
    #pipelines = pl.read_csv('pipelines.csv')
    #fields = pl.read_csv('fields.csv')
    #population_aus = pl.read_csv('population_aus_2018-10-01.csv')# .head(100000)
    #test_data  = test_data.rename({'route_linestring' : 'geom'})
    #test_data = test_data.rename({'convex_hull' : 'geom'})
    return


@app.cell
def _(MapWidget, pl):
    map = MapWidget()
    map.add_data('population', pl.read_csv('test_data/population_aus_2018-10-01.csv').head(1000000))
    #map.add_data('fields', fields)
    # map.add_data('pipelines', pipelines)
    map.add_layer('population', 'heatmap')
    map.add_filter('population', 'longitude')
    #map.add_layer('fields', 'fill')
    # map.add_filter('fields', '')
    # map.add_layer('pipelines', 'line')
    return (map,)


@app.cell
def _():
    #map.add_layer('fields', 'circle')
    return


@app.cell
def _():
    #map_widget = map.show()
    #legend = map.legend()
    return


@app.cell
def _():
    return


@app.cell
def _(map, mo):
    widget = map.show()
    layer_options = map.layer_options()
    filter_options = map.filter_options()
    mo.hstack([
        mo.vstack([
            mo.md("### Layers"),
            mo.ui.tabs({key: mo.accordion(
                {key_2 : layer_options.elements[key][key_2] for key_2 in layer_options.elements[key]}
            ) for key in layer_options.elements}), 
            mo.md("### Filters"),
            mo.ui.tabs({key: mo.accordion(
                {key_2 : filter_options.elements[key][key_2] for key_2 in filter_options.elements[key]}
            ) for key in layer_options.elements})
            ]), 
        widget
        ], widths=[1, 3])
    return (widget,)


@app.cell
def _(map, widget):
    widget.value
    map.get_data_in_bounds("", 'population')
    return


@app.cell
def _(map):
    con = map.tile_server.connect()
    return


@app.cell
def _():
    #map.m.observe(yo, names=['view_state', 'clicked'])
    return


if __name__ == "__main__":
    app.run()
