# mapso

A map widget for python with its own in-process DuckDB tile server.

![Vessel trajectories on a mapso map](https://raw.githubusercontent.com/abrichardson00/mapso/main/docs/assets/gallery/vessels-dark.jpg)

**[Docs and live demos](https://abrichardson00.github.io/mapso/)**

## Features

- **👍 An [anywidget](https://anywidget.dev).** Works with marimo and
  [Jupyter](https://abrichardson00.github.io/mapso/user_guide/jupyter/) notebooks or
  [Shiny](https://abrichardson00.github.io/mapso/user_guide/shiny/) apps. Support for VS Code,
  Colab, and more are in the [roadmap](https://abrichardson00.github.io/mapso/roadmap/#notebooks-and-apps).
- **👍 Exportable to WebAssembly[\*](https://abrichardson00.github.io/mapso/roadmap/#webassembly).**
  Export a built map as a static page - Python, DuckDB and mapso can run in the reader's
  browser, with no server behind it.
- **👍 Query the map.** Get the rows under a click, inside a drawn polygon or in the
  viewport, as lazy DuckDB relations (dataframes via `.pl()` / `.df()`).
- **👍 Dynamic layers.** Layers whose data you replace from Python whenever you like, e.g.
  updated when certain layers are clicked.
- **👍 Controls.** Synced widgets to restyle layers (colour, palette, size, layer type) and
  filter them (histograms you drag across to pick a range, category lists) - the same state
  in every view of the map.
- **👍 Big datasets, many formats.** Provide a dataframe, file (parquet, CSV, GeoJSON,
  anything GDAL reads), SQL query or an ibis table. It is built once into a zoom pyramid of
  parquet files (live on disk, not memory), and only the tiles in view are read and sent to
  the browser. Specify extra partitions for the build if further optimization is needed.
- **👍 Data needn't live on your machine.** Build from a URL on http or s3/gs/az blob
  storage. The generated tiles can be stored and read remotely too, like the
  [vessel example](https://abrichardson00.github.io/mapso/examples/vessels/dashboard/) showcases.

## Getting started

Install mapso.

```bash
uv add "mapso[marimo]"  # or mapso[jupyter], mapso[shiny], or pip install
```

Add your data and a layer. With no options, the layer picks its own styling.

```python
from mapso.marimo import Map  # or mapso.jupyter / mapso.shiny

m = Map()
# a dataframe, a path or glob, a URL (http, s3, gs, az), a SQL query, an ibis table...
m.add_data("quakes", "earthquakes.parquet", selected_by=["bounds"])
m.add_circle_layer("quakes")  # can add 'color', 'color_by', 'opacity_by' etc here if you want
```

Show the layer controls in a notebook cell (change color, size, opacity etc).

```python
m.layer_control()
```

Show the map in its own notebook cell.

```python
m
```

Query what is in view. In marimo, this cell re-runs every time the map moves.

```python
m.get_data_in_bounds("quakes").pl()
```

In Jupyter the reactive logic is less slick, but you can add an output that redraws itself
as the map moves (see [Jupyter](https://abrichardson00.github.io/mapso/user_guide/jupyter/)).

```python
m.selection_output("quakes", "viewport")
```

## Examples

`examples/` has marimo notebooks over public data, from 12k ports up to 4.2M Overture road
segments, 8.8M AIS positions and 13M population cells:

```bash
uv sync
uv run marimo edit examples/17_vessel_trajectories.py
```

See [examples/README.md](examples/README.md), or run them in the browser on the
[docs site](https://abrichardson00.github.io/mapso/examples/).

## Further reading

- [Why another Python map library?](https://abrichardson00.github.io/mapso/blog/why-mapso/)
- [How it works](https://abrichardson00.github.io/mapso/user_guide/how_it_works/)

## Contributing

Contributions are welcome! Open pull requests against the **`develop`** branch, not `main`:
`main` is what is released to PyPI and deployed as the docs site.

```bash
uv sync                 # installs mapso (editable) with the dev and docs dependencies
uv run pytest           # the test suite
uv run ruff check       # lint
uv run python scripts/build_docs.py --serve    # the docs site, with its WASM demos
(cd js && npm install && npm run build)        # after changing js/: rebuild the widget bundle, and commit it
```

- Keep a PR to one change, and add or update tests for it.
- Add a line under **Unreleased** in `CHANGELOG.md` for anything a user would notice.
- Don't bump the version: releases are cut from `main` by the maintainer.
- Example data must be public (see `examples/example_data.py`).

The [docs](https://abrichardson00.github.io/mapso/) and `AGENTS.md` should describe how the codebase fits together.

## License

MIT
