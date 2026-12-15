# Notebooks and apps

Each integration's `Map` is the [Map](map.md) with what its host needs added. Only the
additions are listed here.

## marimo

`from mapso.marimo import Map`: the map is itself a reactive marimo UI element.

::: mapso.ui.marimo.MarimoMap
    options:
      inherited_members: false
      show_root_full_path: false

::: mapso.ui.marimo.filter_options.filter_options
    options:
      show_root_full_path: false

::: mapso.ui.marimo.filter_options.filter_controls
    options:
      show_root_full_path: false

::: mapso.ui.marimo.layer_options.layer_options
    options:
      show_root_full_path: false

::: mapso.ui.marimo.synced_select
    options:
      show_root_full_path: false

::: mapso.ui.marimo.synced_range
    options:
      show_root_full_path: false

::: mapso.ui.marimo.SyncedRange
    options:
      show_root_full_path: false

## Jupyter

`from mapso.jupyter import Map`.

::: mapso.ui.jupyter.JupyterMap
    options:
      inherited_members: false
      show_root_full_path: false

## Shiny

`from mapso.shiny import Map`.

::: mapso.ui.shiny.ShinyMap
    options:
      inherited_members: false
      show_root_full_path: false
