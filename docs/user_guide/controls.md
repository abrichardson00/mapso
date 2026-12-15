# Synced controls and dashboards

mapso's filter controls are widgets whose state lives in the **kernel**, on the map's
filter. That is what makes a dashboard built from a marimo notebook consistent across
every view of it: the notebook, a second browser tab, a marimo-studio view.

## The recipe

```python
from mapso.marimo import Map

m = Map()
m.add_data("quakes", "quakes.csv", selected_by=["bounds", "polygon", "click"])
m.add_circle_layer("quakes", color_by="Depth", size_by="Magnitude")
m.add_filter("quakes", "DateTime")                 # a range filter on the timestamp
m.add_filter("quakes", "MagType")                  # a multi-select on a category

controls = m.controls()                            # one synced widget per filter
time_control = controls[("quakes", "DateTime")]    # display it anywhere
mode = m.selection_mode_control("quakes")          # viewport / polygons / click
```

Then, in any other cell, plain Python or SQL over the map:

```python
time_control                                       # reference it: re-run on every range change
m.get_selection("quakes", mode.value).pl()         # -> any chart or KPI
```

`get_selection` returns the raw features in the chosen selection, with the map's
filters applied: the ones in view, inside the drawn polygons, or at the last click.
The mode control offers only the modes the source's `selected_by` allows, and the filter
controls count the same selection (crossfilter): the quakes in view, in the polygons or
at the click. There is deliberately no "auto" mode: a stray click would pin the
selection to that click.

There is no linking code to write: picking a range filters the map, the map's selection getters
honour the filter, and the cell re-runs because it references the control.

## What you get

- **A range histogram** for every range filter (numeric or timestamp): drag across the
  bars to pick a range, drag its edges to resize, drag the body to move, click outside or press
  *clear* to remove. The range shows above the chart.
- **A category list** for every multi-select filter: click a value to toggle it, *all* /
  *none*, alt-click to keep only that value.
- **A selection-mode select** (`m.selection_mode_control(source)`), whose value goes
  straight to `m.get_selection(source, mode)`.
- `synced_select(options, value, label)` (from `mapso.marimo`) for any other
  one-of-many choice (a metric, a grouping) that must look the same in every view.

The controls are plain anywidgets (`mapso.widget.controls`), so `m.controls()` works in
Jupyter and Shiny too. In marimo, `m.controls()` wraps them as reactive marimo elements.

## Why not `mo.ui.altair_chart` / `mo.ui.dropdown`

marimo keeps an input element's value in the browser that set it. The kernel receives it
and stores it, but never sends it to the *other* open views. Selecting a range on an altair chart
in one view filtered the map everywhere, while the other views' charts showed no range.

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
the same widgets come back and the picked range is kept. A filter that still keeps every row is a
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

## Restyling layers

`m.layer_control()` is a synced control for the map's layers. For each layer it shows
visibility, colour (a column plus a palette, or a single colour), opacity and the sizes
that layer type has: circle size, line width, text size, extrusion height, and heatmap
radius and weight. Each size can be scaled by a column. Sliders restyle the map while you
drag. As with the filters, the state is the kernel's: a change in any view shows in every
view of the map and of the control.

```python
m.layer_control()                                  # display it anywhere
```

The same change from code, which also moves the control:

```python
m.update_layer("quakes_circle_layer", color_by="MagType", colormap="Bold", size=5)
m.update_layer("quakes_circle_layer", color="#d81b60")      # one colour
m.update_layer("quakes_circle_layer", size_by=None)         # fixed size again
m.update_layer("quakes_heatmap_layer", visible=False)
```

`update_layer` takes the arguments of the `add_*_layer` call that made the layer, plus
`visible`. An argument that layer type does not have raises an error (a line has `width`,
not `size`).

Each layer card also has a type picker. It offers the types that suit the source's
geometry: points can be circles, a heatmap or labels; polygons can also be a fill, 3D
extrusions or outlines. Switching swaps the layer on the map in place, with no reload.
The map keeps one layer object per type under the layer's name, so switching back to a
type restores the style it had. From code:

```python
m.set_layer_type("quakes_circle_layer", "heatmap")   # same name, now drawn as a heatmap
```

## Light and dark basemaps

The marimo, Jupyter and Shiny maps default to `theme="auto"` (the plain `mapso.Map` takes
it too): every view shows a light basemap (voyager) or a dark one (dark-matter) to match
its page, and swaps it when the page's scheme changes. The page is a marimo notebook's
theme, or a docs site's toggle. Pass a `(light, dark)` pair of style names to choose the two, or one style
name for a fixed basemap.

## Tooltip style

Hover tooltips are themed with CSS variables. With none set they follow the host's
theme: a marimo notebook's colours and font, JupyterLab's, or a Studio view's (see
[In a marimo-studio view](#in-a-marimo-studio-view)). To set them from Python:

```python
m = Map(tooltip_style={
    "background": "var(--brand-bg, #fff)",        # any CSS value; var() follows the page
    "color": "var(--brand-fg, #222)",
    "muted": "var(--brand-fg-muted, #666)",        # the column names
    "accent": "var(--brand-accent, #00796b)",      # a stripe along the top
    "font_family": "Inter, sans-serif",
})
m.set_tooltip_style({...})                         # change it later, in every view
```

The other keys are `border`, `radius`, `shadow`, `padding`, `font_size` and
`max_width`, plus any `--custom-property`. A string instead of a dict is raw CSS for the
`.mapso-tooltip` popup, for example `".mapso-tooltip th { text-transform: uppercase }"`.
The default template is a `table.mapso-tt` of column/value rows. The CSS is scoped to its
own map. A host page can also set the `--mapso-tooltip-*` variables itself (and
`--mapso-control-accent` / `--mapso-control-font` for the controls).

## In a marimo-studio view

A view places the map and the controls with `<marimo-cell name="..." />`. Everything
else - state in every view, the picked ranges, the layer control, light/dark - is mapso's.
What the view decides, it decides in its own CSS:

```css
/* the map's height, for this layout (overrides the notebook's Map(height=...)), and the
   same value reserves the space while Python loads */
.map-host {
  --mapso-map-height: 560px;
  display: block;
  min-height: var(--mapso-map-height);
}

/* the view's palette for every cell: marimo's own output, mapso's controls and tooltips */
:root {
  --marimo-cell-font: "Inter", sans-serif;
  --marimo-cell-foreground: #1f2328;
  --marimo-cell-surface: #ffffff;          /* tooltips and other floating surfaces */
  --marimo-cell-muted-foreground: #59636e;
  --marimo-cell-border-color: #0000001a;
  --marimo-cell-accent: #00796b;           /* the controls' accent, the tooltip's stripe */
  --marimo-cell-radius: 8px;
}
```

Set marimo-studio's `--marimo-cell-*` variables, not marimo's own (`--background`,
`--primary`, ...): Studio re-declares those on every cell, so values set on the page
never reach one. With nothing set, a view gets the browser's light or dark defaults.
