# Examples

Runnable marimo notebooks. The project installs editable (`uv sync`), so imports resolve
with no `PYTHONPATH`:

```bash
uv sync                                    # once (installs the package editable)
uv run marimo edit examples/01_quickstart.py
```

Synthetic-data notebooks (no files needed, `import synthetic`):

- **01_quickstart.py** — points on a map; draw a polygon to select, see the selection as a
  live table.
- **02_time_filtering.py** — a timestamped dataset with a range-filter slider; filtering
  stays correct even on the aggregated (zoomed-out) view.
- **03_benchmark.py** — pick a row count / storage backend / temporal type and measure
  build + render time as the dataset grows.

Real-data notebooks (read from `test_data/` at the repo root). One or two maps each, so no
single notebook renders a wall of maps:

- **04_points.py** — circle + text layers (world ports).
- **05_lines.py** — line layer (~27k pipelines).
- **06_polygons.py** — fill layer (~37k oil & gas fields).
- **07_heatmap.py** — heatmap (California earthquakes).
- **08_earthquakes.py** — one dataset styled richly (size by magnitude, colour by depth)
  with a synced time-range control (`m.controls()`), a synced selection-mode select, and
  polygon/click selection returning the underlying quakes. Has a marimo-studio dashboard
  view (`examples/__marimo__/studio/08_earthquakes`, served at `/dashboard/`): the brush
  and the mode show the same in the notebook and the view.
- **09_multi_layer.py** — several layers on one map: separate sources (fill + line +
  circle), and a single mixed-geometry source via `add_geometry_layer` (fill for polygons,
  line for lines + polygon outlines, circles for points, in one call).
- **10_population.py** — a heavy stress test (~13M points) using `storage="cube_parquet"`.

Most notebooks also end with live preview cells below the map: the **bounds
selection** and **polygon selection** as polars dataframes (first 10 rows), and a
`m.debug_summary()` cell reporting what the render cache did on the last view update
(refetch / skipped / world-cache push, buffered bounds, world-cache freshness). All of
these re-run on every pan/zoom/draw because they reference the reactive map variable.

Simplification is automatic — just `add_data` then a layer. The default policy keys off
geometry complexity (vertex density), so sparse points stay full while vertex-heavy
lines/polygons are pre-simplified for zoomed-out views and shown in full when you zoom in.

Styling is set with the per-type layer helpers, e.g.
`m.add_circle_layer(src, color="Bold", color_by="category", size=4, size_by="value")`,
`m.add_line_layer(..., width=..., width_by=...)`, `m.add_fill_extrusion_layer(..., height=..., height_by=...)`,
`m.add_text_layer(..., text_by=...)`, `m.add_heatmap_layer(..., weight_by=...)`. `color`
takes a colormap name or a solid colour (hex / named).

Synthetic datasets come from `synthetic.py` (`clustered_points`, `grid_polygons`, `lines`,
`timestamped_points(n=...)`, ...).

No-data notebook (downloads nothing to the repo; reads Overture Maps' public GeoParquet):

- **12_overture.py** - global buildings and points of interest straight from
  [Overture Maps](https://overturemaps.org). Coarse zooms render from a small local tile
  cache built over a bounding box; zooming in streams full detail live from their S3.
