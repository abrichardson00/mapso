# Getting Started

/// marimo-embed
    height: 400px
    mode: read
    app_width: medium

```python
@app.cell
def __():
    import marimo as mo
    name = mo.ui.text(placeholder="Enter your name")
    name
    return

@app.cell
def __():
    mo.md(f"Hello, **{name.value or '__'}**!")
    return
```

///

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
 
