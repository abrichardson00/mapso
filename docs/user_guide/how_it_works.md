# How it works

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

The build itself runs in DuckDB, which spills to disk past its memory limit (40% of
available memory by default, `Map(memory_limit=...)`). It starts by copying the input
into a DuckDB table, so a guard stops inputs estimated over 2 GB and suggests partition
columns: `add_data(partitions=[...])` builds one partition at a time.
`override_big_data_warning=True` turns the guard off. Memory used by GEOS geometry
operations (unions of lines and polygons) sits outside DuckDB's limit. The
[roadmap](../roadmap.md#larger-than-memory) lists what could lift these limits.
