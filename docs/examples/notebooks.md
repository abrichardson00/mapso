---
title: All notebooks
---

# All notebooks

The marimo notebooks in
[`examples/`](https://github.com/abrichardson00/mapso/tree/main/examples) run on your
machine with the full library. Their data is public and downloaded on first use by
`examples/example_data.py`.

```bash
git clone https://github.com/abrichardson00/mapso && cd mapso
uv sync
uv run marimo edit examples/17_vessel_trajectories.py
```

| notebook | shows |
|---|---|
| `01_quickstart.py` | the whole API on synthetic data: a filter, rows in view, rows in a polygon |
| `02_time_filtering.py` | 6M timestamped points with a brushable time histogram |
| `04_points.py` | the world's 12k ports: circle and text layers, filters, selections |
| `05_lines.py` | 4.2M road segments in the Benelux (Overture), km of network in view |
| `06_polygons.py` | 1.4M land use polygons, clipped hectares inside a drawn polygon |
| `07_heatmap.py` | California seismicity as a heatmap weighted by magnitude |
| `08_earthquakes.py` | the [demo app](earthquakes/dashboard.md): synced controls, selection modes, a Studio dashboard |
| `09_multi_layer.py` | several sources and layer types on one map |
| `10_population.py` | 13M population cells in Australia: count the people in a polygon |
| `11_ais.py` | a day of US vessel traffic, 344k tracks: time brush, vessel types, click to identify |
| `12_overture.py` | Overture buildings and places streamed from S3, no extract |
| `14_vector_tiles.py` | vector tiles and GeoJSON rendering side by side |
| `15_wasm_tiles.py` | a pre-built tile set shown without the spatial extension, as in WebAssembly |
| `17_vessel_trajectories.py` | **dynamic layers**: every vessel's last 2 hours as a tile set, fading back in time; click a trajectory, or draw a polygon for up to fifteen, to expand it to five days in a time window brushed on a histogram, with a layer control; data read over HTTP from a git repository ([in the browser](vessels/marimo.md)) |
| `18_live_remote.py` | **remote data**: USGS's live earthquake feed read from its URL, with refresh |
