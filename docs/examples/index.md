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

-   :lucide-layout-dashboard: __[Dashboard (marimo Studio)](earthquakes/dashboard.md)__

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

    A Shiny for Python app run by shinylive: brushable time and magnitude histograms,
    the layer control, and a table that follows the map.

</div>

## More

<div class="grid cards" markdown>

-   :lucide-library: __[All notebooks](notebooks.md)__

    ---

    Fifteen marimo notebooks to run locally: 4M road segments, 13M population cells,
    a day of vessel traffic, Overture streamed from S3, dynamic layers, live remote data.

</div>
