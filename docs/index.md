---
hide:
  - navigation
  - toc
---

<div class="mapso-hero" markdown>

# mapso

Large geospatial datasets on a map in your notebook - fast at every zoom - and back out
as dataframes for whatever you select.

[Try the demo](examples/earthquakes.md){ .md-button .md-button--primary }
[User guide](user_guide/index.md){ .md-button }

</div>


A map widget for rendering larger-than-memory(?) datasets in a few lines

=== "example1"

    === "map"
        yo

    === "code"
        ```python
        import polars as pl
        from mapso.ui.marimo import Map

        population_df = pl.read_csv('path/to/my/dataset.csv')

        map = Map()  # <- hosts a tile server on localhost on a seperate thread 
        map.add_data('population', population_df) 
        map.add_layer('circle', 'population')
        map
        ```

=== "example2"

    === "map"
        mamma

    === "code"
        ```python
        import polars as pl
        from mapso.ui.marimo import Map

        population_df = pl.read_csv('path/to/my/dataset.csv')

        map = Map()  # <- hosts a tile server on localhost on a seperate thread 
        map.add_data('population', population_df) 
        map.add_layer('circle', 'population')
        map
        ```

mapso dynamically serves datasets as vector tiles from an in-process DuckDB database. 

When used in a Marimo notebooks, one can interact with the map in a range of ways:

- query data from the map (returned as Polars dataframes) based on the current view and/or drawn polygon selections.
- run python cells when certain updates occur (e.g. fetch data + run logic when map view updated)
- add 'dynamic data sources' whose data can be continually updated (perhaps based on dynamically queried data from another source on the map)
- add ui elements for [Kepler.gl](https://kepler.gl)-style layer editing (adjusting the colors / thickness)
- add ui elements for filtering the data


mapso is build on top of Maplibre - specifically the [py-maplibre](https://github.com/eoda-dev/py-maplibregl) wrapper. 


# Limitations 

- In Marimo notebooks, if a DynamicSource has it's data set after the layer/filter legend options are created, you need to re-run the cell that creates the options to see the source's columns reflected in the dropdowns etc.

- Switching to the app view in Marimo doesn't show the map. Restarting the kernel, switching to app view, and **then** running all cells seems to render the map fine. 


# TODOs

## VectorTileSource

Add a vector tile url as an input source, which shows up on the map, but also maintains the current viewed data as a SQL table in DuckDBTileServer. 

For DuckDBTileServer: 
 - fetch each tile, convert to geojson, then to DuckDB table. Writing probably complicated due to concurrency - maybe need one writing thread and other threads add data to a 'to-write' queue. 
 - Then with each write also re-filter the entire table to be the 'content within the map bounds'? Sounds inefficient, but a good starting point?
 - For this table, dont need to precompute simplified tables. Need logic to handle this being different to the other tables.
 - But otherwise, can serve these tables just the same as other tables
 
