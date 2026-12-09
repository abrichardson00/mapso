# Synced controls and dashboards

mapso's filter controls are widgets whose state lives in the **kernel**, on the map's
filter. That is what makes a dashboard built from a marimo notebook consistent across
every view of it: the notebook, a second browser tab, a marimo-studio view.

## The recipe

```python
from mapso.ui.marimo import MarimoMap, synced_select

m = MarimoMap()
m.add_data("quakes", "quakes.csv", selected_by=["bounds", "polygon", "click"])
m.add_circle_layer("quakes", color_by="Depth", size_by="Magnitude")
m.add_filter("quakes", "DateTime")                 # a range filter on the timestamp
m.add_filter("quakes", "MagType")                  # a multi-select on a category

controls = m.controls()                            # one synced widget per filter
time_control = controls[("quakes", "DateTime")]    # display it anywhere
```

Then, in any other cell, plain Python or SQL over the map:

```python
time_control                                       # reference it: re-run on every brush
m.get_data_in_bounds("quakes").pl()                # -> any chart or KPI
```

There is no linking code to write: a brush filters the map, the map's selection getters
honour the filter, and the cell re-runs because it references the control.

## What you get

- **A histogram with a brush** for every range filter (numeric or timestamp). Drag to
  select, drag the edges to resize, drag the body to move, click outside or press
  *clear* to remove. The range shows above the chart.
- **A category list** for every multi-select filter: click a value to toggle it, *all* /
  *none*, alt-click to keep only that value.
- `synced_select(options, value, label)` for a one-of-many choice that is not a map
  filter (a selection mode, a metric) but must still look the same in every view.

The controls are plain anywidgets (`mapso.widget.controls`), so `Map.controls()` works in
Jupyter too. `MarimoMap.controls()` wraps them as reactive marimo elements.

## Why not `mo.ui.altair_chart` / `mo.ui.dropdown`

marimo keeps an input element's value in the browser that set it. The kernel receives it
and stores it, but never sends it to the *other* open views. Brushing an altair chart in
one view filtered the map everywhere, while the other views' charts showed no brush.

The rule: **anything that must look the same in every view has to come from state the
kernel owns and pushes to the views.** mapso's controls do exactly that:

- the value is a synced trait on the widget, so a view that mounts later gets it with the
  model's state;
- when a view changes it, the kernel applies the change to the map filter and re-sends the
  trait to every view (marimo does not relay one browser's write to the others);
- each view ignores an update equal to what it already shows, so there is no loop.

## Crossfilter

With `m.crossfilter = True` (the default) every control also re-counts its bins after each
view update and filter change, for the current viewport and the *other* filters on its
source. The muted bars are the whole dataset, the coloured bars the current state. The
counts come through the same parquet read path as the render: exact for dimensions and at
full resolution, an estimate for a measure column on an aggregated tile (it is binned by
its per-bin mean, like the render). Set `m.crossfilter = False` to skip the extra query per
move.

## Re-running cells

Controls are built once per filter and start from the filter's current state, so a cell
that calls `m.controls()` can re-run freely (it usually does, since it references `m`):
the same widgets come back and the brush is kept. A filter that still keeps every row is a
no-op (`Filter.is_noop()`): it is left out of the render SQL, so merely displaying a
control never triggers the full-resolution fallback.

For a cell that references only the map, `m.filters_changed` (a marimo state getter)
re-runs it on any filter change. marimo tracks state by GLOBAL NAME, so bind it to a
variable in the cell that builds the map and reference that variable - calling
`m.filters_changed()` directly is not seen:

```python
# the cell that builds the map
filters_changed = m.filters_changed

# a cell that should follow the filters
filters_changed()
m.get_data_in_polygons("quakes").pl()
```
