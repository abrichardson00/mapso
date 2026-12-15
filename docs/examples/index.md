---
title: Examples
hide:
  - navigation
  - toc
---

# Examples

Each example runs entirely in your browser: Python, DuckDB and mapso compiled to
WebAssembly, with no server behind the page. The first load downloads the Python
runtime, so it takes a little while.

## California earthquakes

64,000 magnitude 2.5+ earthquakes since 1990 from the USGS catalogue, the same map built
four ways. Filter by time and magnitude, restyle the layer, and select quakes by
viewport, drawn polygon or click.

<div class="grid cards" markdown>

-   :lucide-layout-dashboard: __[Dashboard (marimo studio)](earthquakes/dashboard.md)__

    ---

    A designed dashboard: the map, synced histograms, and the selection compared with the
    whole catalogue.

-   :lucide-notebook-pen: __[Notebook (marimo)](earthquakes/marimo.md)__

    ---

    The marimo notebook behind the dashboard, open for editing: cells re-run on every map
    interaction, and you can change one and run it in your browser.

-   :lucide-notebook: __[Notebook (Jupyter)](earthquakes/jupyter.md)__

    ---

    The same map in JupyterLite, with live tables driven by selection callbacks. Choose
    **Run > Run All Cells** to start it.

-   :lucide-app-window: __[App (Shiny)](earthquakes/shiny.md)__

    ---

    A Shiny for Python app run by shinylive: time and magnitude range histograms,
    the layer control, and a table that follows the map.

</div>

## Vessel trajectories

Five days of AIS in US waters: the last 2 hours of every vessel that moved, about
12,000 trajectories fading back in time, drawn from a zoom pyramid. Click one to expand
it to its full five days with a label at its latest position; drag across a histogram of
the hours to narrow the time window, pick vessel types, and restyle the layers beside the
map. The data is not part of this site: the notebook reads a tile set and parquet files
from a git repository over HTTP, and a click fetches only the row group holding that
vessel's trajectory.

<div class="grid cards" markdown>

-   :lucide-layout-dashboard: __[Dashboard (marimo studio)](vessels/dashboard.md)__

    ---

    A designed dashboard: the map with the vessel type filter, the hours histogram and
    the layer styles beside it, and the clicked vessel's details above.

-   :lucide-notebook-pen: __[Notebook (marimo)](vessels/marimo.md)__

    ---

    The marimo notebook behind the dashboard, open for editing: dynamic layers set from
    Python on each click, the vessel's trajectory and a label with its name and type.

</div>

## More

<div class="grid cards" markdown>

-   :lucide-library: __[All notebooks](notebooks.md)__

    ---

    Fifteen marimo notebooks to run locally: 4M road segments, 13M population cells,
    a day of vessel traffic, Overture streamed from S3, dynamic layers, live remote data.

</div>
