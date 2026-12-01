# Next: synced map controls for marimo dashboards

> **Status (2026-11-04): landed.** All four steps below are implemented; the design
> section is now described in AGENTS.md ("Architecture: synced controls") and
> docs/user_guide/controls.md. What exists:
>
> - `mapso/widget/controls.py` - `RangeControl` (histogram + brush), `CategoryControl`,
>   `SelectControl`: Python-owned value, re-broadcast to every view on a view's write
>   (js/src/controls.js, a second dependency-free esbuild bundle).
> - `mapso/map/controls.py` + `mixins/controls.py` - `Map.controls()` / `Map.control()`,
>   filter <-> control bindings, `on_filter_change`, crossfilter (`map.crossfilter`,
>   bins re-counted for the viewport + the OTHER filters via the render's read path).
> - `mapso/ui/marimo/filter_options.py` - `filter_controls` / `filter_options` keep their
>   shapes on top of `Map.controls()` (altair is gone); `MarimoMap.controls()`,
>   `MarimoMap.filters_changed`, `synced_select`. The `map._filter_controls` cache is
>   gone: controls start from the filter, so re-running a cell keeps the brush.
> - examples/08_earthquakes.py uses `m.controls()` and `synced_select`; the Studio view
>   is unchanged (it projects the same cells). tests/test_controls.py covers state
>   round-trips, broadcast, no-op start, dates, crossfilter, listeners, the marimo
>   wrappers. scripts/check_synced_controls.py is the Playwright two-page check
>   (notebook + Studio view, both directions, late-mounting view) - it passes.
>
> One thing the plan did not foresee: marimo binds a widget's comm AND the virtual file
> serving its ESM to the cell that created the widget and disposes both when that cell
> re-runs - so a control created by a cell that references `m` died on the first pan
> ("Model not found" in every view). `bind_widget_to_cell` re-homes those lifecycle
> items to the map's cell (private marimo API; see AGENTS.md). Not done: the selection
> getters are untouched, as planned; `pyproject`'s marimo extra still lists altair
> (unused by mapso now, harmless).


Handoff for a fresh agent. Read AGENTS.md first, especially "Architecture: the map widget".

## The goal

People and agents should be able to build interactive maps and dashboards, in the marimo
notebook and in marimo-studio views, where:

- controls in ANY view change what the map shows (filters), and
- charts and KPIs in ANY view update from what the map shows (viewport, filters, drawn
  polygons, clicks),
- and all the data and interaction logic is plain Python functions or DuckDB SQL. Nobody
  should have to write linking code.

## What already works

marimo computes a cell's OUTPUT in the kernel and sends it to every open view. So
"Python/SQL over the map's state → output" already syncs everywhere. This was verified in
a Studio view: a KPI cell over `m.get_data_in_selected_polygons(...)` went
54,936 → 43,278 → 3,061 in the notebook and in Studio together. The map itself syncs
because `mapso.widget.MapWidget` (src/mapso/widget/widget.py) keeps its state in Python
and pushes it to every view: a view sends "ready" and gets a `snapshot()`, then follows
the broadcast ops.

The selection getters (`get_data_in_bounds`, `get_data_in_polygon(s)`,
`get_data_in_selected_polygons`, `get_clicked_data`) return lazy DuckDB relations and
honour the active filters. They are the output API and need no changes.

## What is broken, and why

In examples/08_earthquakes.py the time filter is an `mo.ui.altair_chart` brush, made by
`filter_controls()` in src/mapso/ui/marimo/filter_options.py. Brushing it in one view
filters the map in all views, but the OTHER views' charts never show the brush. The
selection-mode `mo.ui.dropdown` in 08 has the same problem.

The cause is in marimo, not altair. An input element's value is held in the browser. The
kernel receives it and stores it in `session_view.ui_values`
(.venv/lib/python3.13/site-packages/marimo/_session/state/session_view.py), but only
replays it when a view (re)connects. It never sends the value to the other open views.
Swapping in a different marimo element would therefore not help.

**Rule: anything that must look the same in every view, including the brush position,
has to come from state the kernel owns and is pushed to the views.**

## The design

1. **The map is the single state store.** It already holds the filters
   (`map.filters[source][name]`: `RangeFilter`, `MultiSelectFilter` in
   src/mapso/map/filters/), the viewport, the drawn polygons and the clicks. A control is a
   VIEW of a map filter, never the owner of a value.
2. **A small set of mapso controls, built the same way as MapWidget:**
   - a histogram with a brush for range and time filters
   - a category control (bars you click, or a multi-select) for `MultiSelectFilter`

   They are anywidgets in src/mapso/widget/, with JS in js/src/ added to the existing esbuild
   bundle (js/build.mjs). Each control's state lives in Python.
   - When a view brushes or clicks, Python updates the map filter (reuse
     `_apply_range_change` in filter_options.py) and then forces the new value out to EVERY
     view with `self.send_state(...)`. marimo does not relay one browser's trait change to
     the other views.
   - The JS ignores an echo equal to what it already shows, so updates don't loop.
   - A view that mounts later shows the current state, because state is a trait and not a
     one-off message.
   - Histogram bins come from what mapso already computes:
     `source.columns[col]["histogram"]`. See `_range_chart` in filter_options.py for how
     timestamp and numeric columns differ.
   - Later, for crossfilter, recompute the bins from the current map state (viewport plus
     the OTHER filters) through the existing SQL path, so the controls also update FROM
     the map.
3. **Outputs stay plain Python and SQL**, with no new concept. The intended recipe for an
   agent:

   ```python
   m.add_data(...)
   m.add_filter("quakes", "time", filter_type="range")
   m.controls()                          # synced widgets, one per filter
   m.get_data_in_bounds("quakes")        # -> any SQL / polars -> any chart or KPI cell
   ```

   An agent can't get the linking wrong, because there's no linking for it to write.

Constraints:
- `filter_controls(m)` keeps its return shape, `(charts[(source, col)], filters_changed)`,
  but returns the new widgets wrapped in `mo.ui.anywidget`, so cells that depend on them
  still re-run. `filter_options()` must keep working on top of it.
- Once controls start from the map's filter, the re-run cache in filter_controls
  (`map._filter_controls`) should be unnecessary. Remove it if re-running the cell keeps
  the brush.
- A filter that still keeps every row counts as a no-op (`Filter.is_noop()`: the range
  spans min..max, or everything is selected). It is left out of the render SQL and the
  cache signature. Controls must start in exactly that state, or merely displaying them
  triggers the raw full-res fallback.

## Rejected alternatives

- **Pure marimo with `mo.state`:** the chart cell reads the filter from state and draws the
  brush there (a vega-lite selection param's initial `value`), and its on-change handler
  writes the filter back. No custom JS, but every brush re-renders the chart in every
  view, including the one being dragged. It's fine as a quick prototype to confirm the
  model, not as the product.
- **Mosaic (uwdata), DuckDB-backed crossfilter:** good design inspiration, but its
  selections live in the browser coordinator, so it has the same cross-view problem.

## Steps

1. Build the histogram-brush widget for ONE range filter (the time filter in 08). Verify
   the notebook and a Studio view stay in sync in BOTH directions, and that the map's
   numbers agree.
2. Add the category control and `m.controls()`. Replace 08's selection-mode dropdown with a
   synced control built the same way.
3. Crossfilter: recompute the bins from the current map state.
4. Update the examples, docs and AGENTS.md so that controls come from mapso by default.
   Add tests in the style of tests/test_widget.py: state round-trips, echo suppression,
   and a late-mounting view gets the current state.

## Practical notes

- Run: `uv run marimo edit examples/08_earthquakes.py`; the Studio view uses marimo-studio
  (marimo 0.25.2, marimo-studio 0.4.1).
- After any change under js/: `cd js && npm install && npm run build`, then RESTART the
  marimo server. anywidget reads `_esm` at import, so a running server keeps the old
  bundle.
- Kill a server with `fuser -k <port>/tcp`, not `pkill -f`, which can kill your own
  shell.
- Browser checks: playwright with the Chromium at
  ~/.cache/ms-playwright/chromium-1243/chrome-linux64/chrome (headless works). Open the
  notebook and the Studio view as two pages on the same session, act in one, and assert
  on the other.
- Studio serves views in a sandboxed iframe (no allow-same-origin). That is why the
  MapLibre origin patch in js/build.mjs exists; keep new widget code free of
  `location.origin` assumptions.
- Don't commit unless asked.
