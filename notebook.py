import marimo

__generated_with = "0.18.4"
app = marimo.App(width="medium", css_file="", sql_output="polars")


@app.cell
def _():
    import marimo as mo
    from ui.marimo.marimo_map import MarimoMap
    from map.map import Map
    import polars as pl
    import numpy as np
    return MarimoMap, mo, np, pl


@app.cell
def _():
    #pipelines = pl.read_csv('pipelines.csv')
    #fields = pl.read_csv('fields.csv')
    #population_aus = pl.read_csv('population_aus_2018-10-01.csv')# .head(100000)
    #test_data  = test_data.rename({'route_linestring' : 'geom'})
    #test_data = test_data.rename({'convex_hull' : 'geom'})
    return


@app.cell
def _(MarimoMap, pl):
    map = MarimoMap()
    # map.add_data('population', pl.read_csv('test_data/population_aus_2018-10-01.csv').head(1000000))
    # map.add_data('fields', fields)
    # map.add_data('pipelines', pipelines)

    # map.add_layer('population', 'circle')
    # map.add_filter('population', 'longitude')
    # map.add_filter('population', 'latitude')
    map.add_data('countries', pl.read_csv('test_data/countries.csv'))
    map.add_layer('countries', 'circle')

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
def _(map):
    from ui.marimo.layer_options import layer_options
    from ui.marimo.filter_options import filter_options

    widget = map.show()
    layer_menu = layer_options(map)
    filter_menu = filter_options(map)
    return filter_menu, layer_menu, widget


@app.cell(hide_code=True)
def _(filter_menu, layer_menu, mo, widget):
    update_watcher = {'map' : widget.value, 'filters' : filter_menu.value} 
    mo.hstack([
        mo.vstack([
            mo.md("### Layers"),
            mo.ui.tabs({key: mo.accordion(
                {key_2 : layer_menu.elements[key][key_2] for key_2 in layer_menu.elements[key]}
            ) for key in layer_menu.elements}), 
            mo.md("### Filters"),
            mo.ui.tabs({key: mo.accordion(
                {key_2 : filter_menu.elements[key][key_2] for key_2 in filter_menu.elements[key]}
            ) for key in filter_menu.elements})
            ]), 
        widget
        ], widths=[1, 3])
    return (update_watcher,)


@app.cell
def _(map, update_watcher):
    update_watcher
    map.get_data_in_bounds('countries')
    return


@app.cell
def _(map):
    con = map.tile_server.connect()
    return


@app.cell
def _(mo):
    button = mo.ui.refresh(default_interval='0.1s')
    button
    return (button,)


@app.cell
def _(button, np):
    button.value 
    np.random.rand()
    return


if __name__ == "__main__":
    app.run()
