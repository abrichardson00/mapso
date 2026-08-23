# Examples

Runnable marimo notebooks. They use in-package synthetic data (`import synthetic`), so
there are no data files to download.

The project installs editable (`uv sync`), so the bare imports resolve with no
`PYTHONPATH`:

```bash
uv sync                                    # once (installs the package editable)
uv run marimo edit examples/01_quickstart.py
```

- **01_quickstart.py** — points on a map; draw a polygon to select, see the selection as a
  live table.
- **02_time_filtering.py** — a timestamped dataset with a range-filter slider; filtering
  stays correct even on the aggregated (zoomed-out) view.
- **03_benchmark.py** — pick a row count / storage backend / temporal type and measure
  build + render time as the dataset grows.

Datasets come from `synthetic.py`:
- `synthetic.clustered_points(n=...)`, `grid_points`, `grid_polygons`, `lines`, ...
- `synthetic.dated_points(n=...)` — high-cardinality `date` column.
- `synthetic.timestamped_points(n=...)` — high-cardinality `ts` column.
