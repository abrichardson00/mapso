import marimo

__generated_with = "0.23.4"
app = marimo.App(width="medium", css_file="", sql_output="polars")


@app.cell
def _():
    import marimo as mo
    from map_package.ui.marimo import Map, layer_options, filter_options
    # from map.map import Map
    import polars as pl
    import numpy as np
    import duckdb

    return Map, duckdb, filter_options, layer_options, mo


@app.cell
def _():
    # pipelines = pl.read_csv('pipelines.csv')
    # fields = pl.read_csv('fields.csv')
    #population_aus = pl.read_csv('population_aus_2018-10-01.csv')# .head(100000)
    #test_data  = test_data.rename({'route_linestring' : 'geom'})
    #test_data = test_data.rename({'convex_hull' : 'geom'})
    from map_package.map.preprocess import preprocess_df

    return


@app.cell(hide_code=True)
def _(mo):
    commutes_df = mo.sql(
        f"""
        INSTALL spatial; LOAD spatial;
        SELECT *, ST_AsText(ST_MAKELINE(ST_POINT(workplace_lng, workplace_lat), ST_POINT(residence_lng, residence_lat))) AS geom FROM 'test_data/uk_commutes.csv'
        """
    )
    return (commutes_df,)


@app.cell
def _(Map, commutes_df):
    map = Map()

    # TODO: 
    # - the summing as well as mean of values when aggregating 
    # - fix filtering 
    # - add time filtering
    # - WHEN CREATING GEOJSON OF DATA ADDED TO MAP, add color and width columns and any other used columns, but then delete all other columns so it is less data. 

    # map.add_data('earthquakes', pl.read_csv('test_data/california_earthquakes.csv'), selected_by=['polygon', 'bounds'])
    # map.add_layer('earthquakes', 'circle')
    map.add_data('commutes', commutes_df.head(10000), selected_by=['polygon', 'bounds'])
    map.add_layer('commutes', 'line')


    # map.add_data('population', pl.read_csv('test_data/population_aus_2018-10-01.csv'), selected_by=['polygon', 'bounds']) # .head(1000000))
    # map.add_data('fields', pl.read_csv('test_data/fields.csv'))
    # map.add_data('pipelines', pl.read_csv('test_data/pipelines.csv'), selected_by=['polygon', 'bounds'])
    # population_test = preprocess_df(pl.read_csv('test_data/population_aus_2018-10-01.csv').head(200))
    # countries_df = preprocess_df(pl.read_csv('test_data/countries.csv'))
    # map.add_data('countries',pl.read_csv('test_data/countries.csv'), selected_by=['polygon', 'bounds'])
    # map.add_layer('pipelines', 'line')

    # map.add_filter('countries', 'longitude')
    # map.add_filter('countries', 'latitude')


    map.add_dynamic_data('test')
    #  map.add_dynamic_data('test2')

    # map.add_layer('countries', 'text')
    map.add_layer('test', 'circle')
    # map.add_layer('test2', 'circle')

    # map.add_filter('countries', 'latitude')
    # map.add_filter('countries', 'longitude')

    # map.add_layer('fields', 'fill')
    # map.add_filter('fields', '')
    # map.add_layer('pipelines', 'line')
    return (map,)


@app.cell
def _(map):
    con123 = map.duckdb_con
    return


@app.cell
def _():
    #map_widget = map.show()
    #legend = map.legend()
    return


@app.cell(hide_code=True)
def _(filter_menu, layer_menu, mo, widget):
    update_watcher = {'map' : widget.value, 'filters' : filter_menu.value} # map.get_data_update_watchers(widget.value, filter_menu.value) #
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
def _(map, random, update_watcher):
    update_watcher
    print(map.current_zoom)
    print(random.randint(0, 10))
    map.get_data_in_polygons('commutes')
    return


@app.cell
def _(map, random, update_watcher):
    update_watcher
    print(map.current_zoom)
    print(random.randint(0, 10))
    # TODO: this isnt working!
    # map.get_data_in_bounds_polars('population')
    return


@app.cell
def _():
    import random

    return (random,)


@app.cell
def _(map):
    map.current_zoom
    return


@app.cell
def _(filter_options, layer_options, map):
    widget = map.show()
    layer_menu = layer_options(map)
    filter_menu = filter_options(map)
    return filter_menu, layer_menu, widget


@app.cell
def _(map):
    map.drawn_polygons
    return


@app.cell
def _():
    # map.get_data_in_polygons('countries')
    return


@app.cell
def _(map):
    map.selected_polygon_ids
    return


@app.cell
def _(map):
    map.not_selected_polygon_ids
    return


@app.cell
def _():
    # map.get_data_in_selected_polygons('population')
    return


@app.cell
def _(duckdb, map, update_watcher):
    update_watcher
    if map.polygons_have_updated():
        print('I did update')
        data_in_polygons = map.get_data_in_selected_polygons('commutes')
        # if data_in_bounds is not None:
        with duckdb.connect() as con2:
            new_data_polygon = con2.sql(f"""
            INSTALL spatial; LOAD spatial; 
            SELECT 'test' AS test, ST_AsText(ST_Centroid(ST_Collect(ARRAY_AGG(ST_GeomFromText(geom))))) AS geom FROM data_in_polygons
            --SELECT 'test' AS test, Country, ST_AsText(ST_Translate(ST_GeomFromText(geom), 0, 5)) AS geom FROM data_in_polygons""").pl()
        map.set_data('test', new_data_polygon)
    else:
        print('I didnt update')
    return


@app.cell
def _(duckdb, map, update_watcher):
    update_watcher
    if map.bounds_have_updated():
        print('I did update')
        data_in_bounds = map.get_data_in_bounds('countries')
        with duckdb.connect() as con3:
            new_data_bounds = con3.sql(f"""
            INSTALL spatial; LOAD spatial; 
            SELECT 'test' AS test, 2 AS yo, ST_AsText(ST_Centroid(ST_Collect(ARRAY_AGG(ST_GeomFromText(geom))))) AS geom FROM data_in_bounds
            --SELECT 'test' AS test, Country, ST_AsText(ST_Translate(ST_GeomFromText(geom), 0, 5)) AS geom FROM data_in_bounds""").pl()
        map.set_data('test2', new_data_bounds)
    else:
        print('I didnt update')
    return


@app.cell
def _(map):
    map.sources['test'].columns
    return


@app.cell
def _(map):
    con = map.duckdb_con
    return


if __name__ == "__main__":
    app.run()
