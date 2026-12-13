---
hide:
  - navigation
  - toc
---

<div class="mapso-hero" markdown>

# mapso

A MapLibre map widget with its own in-process DuckDB tile engine: millions of features,
fast at every zoom, and back out as dataframes for whatever you select.

[Try the demos](examples/index.md){ .md-button .md-button--primary }
[User guide](user_guide/index.md){ .md-button }

</div>

<div class="grid cards" markdown>

-   :lucide-database: __Big data that needn't live on your machine__

    ---

    Hand it a dataframe, a file, a URL on http/s3/gs/az, a SQL query or an ibis table.
    It is built once into a zoom pyramid of parquet tiles, and only the tiles in view
    are sent to the browser. Partition the build to keep big inputs within
    memory[^memory].

-   :lucide-mouse-pointer-click: __Query the map back__

    ---

    The rows under a click, inside a drawn polygon or in the viewport, as lazy DuckDB
    relations (`.pl()`, `.df()`). In a [marimo](https://marimo.io) notebook the cells
    using them re-run on every interaction; Jupyter and Shiny get callbacks.

-   :lucide-layers: __Dynamic layers__

    ---

    Layers whose data you replace from Python whenever you like: the result of a query
    on another layer, recomputed on each click.

-   :lucide-sliders-horizontal: __Controls, Kepler.gl-style__

    ---

    Synced widgets to restyle layers (colour, palette, size, layer type) and filter them
    (histogram brushes, category lists) - the same state in every view of the map.

-   :lucide-globe: __Exportable to WebAssembly[*](roadmap.md#webassembly)__

    ---

    Export a built map as a static page: Python, DuckDB and mapso run in the reader's
    browser, with no server behind it.

-   :lucide-app-window: __Wherever you work__

    ---

    A plain [anywidget](https://anywidget.dev): marimo, [Jupyter](user_guide/jupyter.md),
    [Shiny](user_guide/shiny.md) apps, or any website as a static
    [PMTiles](user_guide/embedding.md) map.

</div>

[^memory]: The build itself runs in DuckDB, which spills to disk past its memory limit;
    see the [roadmap](roadmap.md#larger-than-memory) for what that does and doesn't cover yet.

## Try it

The same 64,000 California earthquakes, built four ways, each running entirely in your
browser: Python, DuckDB and mapso in WebAssembly, with no server. The first load takes a
little while.

[Dashboard (marimo Studio)](examples/earthquakes/dashboard.md){ .md-button .md-button--primary }
[Notebook (marimo)](examples/earthquakes/marimo.md){ .md-button }
[Notebook (Jupyter)](examples/earthquakes/jupyter.md){ .md-button }
[App (Shiny)](examples/earthquakes/shiny.md){ .md-button }

## A map in a few lines

=== "Any data"

    ```python
    from mapso.ui.marimo import MarimoMap   # or mapso.map.Map in Jupyter

    m = MarimoMap()
    # a dataframe, a path or glob, a URL (http, s3, gs, az), a SQL query, an ibis table...
    m.add_data("roads", "s3://my-bucket/roads/*.parquet", selected_by=["bounds", "polygon"])
    m.add_line_layer("roads", colormap="Bold", color_by="class")
    m
    ```

=== "Query it back"

    ```python
    # lazy DuckDB relations; in marimo, cells using them re-run on every pan, draw and click
    in_view = m.get_data_in_bounds("roads", full_resolution=True)
    in_polygon = m.get_data_in_polygons("roads")

    in_view.aggregate("class, count(*) AS segments", "class").order("segments DESC").pl()
    ```

=== "Dynamic layers"

    ```python
    m.add_dynamic_data("nearby")
    m.add_circle_layer("nearby", color="orange")

    # in a cell that re-runs on each click:
    hit = m.get_clicked_data("ports").limit(1).pl()
    if len(hit):
        m.set_data("nearby", f"""
            SELECT * FROM 'ships.parquet'
            WHERE ST_DWithin(geom, ST_GeomFromText('{hit["centroid"][0]}'), 0.5)
        """)
    ```

=== "Controls"

    ```python
    m.add_filter("quakes", "magnitude", filter_type="range")
    m.add_filter("quakes", "time", filter_type="range")

    controls = m.controls()          # a brushable histogram per filter
    layers = m.layer_control()       # colour, palette, size, opacity, layer type
    ```

=== "Export to WASM"

    ```python
    # with the full library: build once, write a tile set
    m.export_tiles("quakes", "public/quakes")

    # in a WASM notebook (no spatial extension needed): show it, filter it, query it
    m = MarimoMap()
    m.add_tiles("quakes", "public/quakes", selected_by=["bounds", "click"])
    ```

## How it works

```mermaid
flowchart LR
    A["Your data<br/>frame, file, URL, SQL, ibis"] --> B["DuckDB<br/>(in-process)"]
    B --> C["Zoom pyramid<br/>parquet tiles on disk"]
    C -- "vector tiles,<br/>per tile in view" --> D["MapLibre widget<br/>in the notebook"]
    D -- "clicks, polygons,<br/>viewport" --> E["Selections<br/>DuckDB relations"]
    C --> E
```

There is no HTTP server: the browser asks for tiles over the widget's own connection to
Python, and DuckDB answers each from the parquet pyramid. Zoomed out, a tile holds
aggregates (counts and means per screen bin and category), so filters stay exact; zoomed
in, it holds the real features.
