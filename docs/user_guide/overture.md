# Overture Maps

[Overture Maps](https://overturemaps.org) publishes global buildings, places, roads,
addresses and administrative boundaries as GeoParquet on public S3. `add_overture` maps it
directly — no download step, no data files in your repo:

```python
from mapso.ui.marimo import MarimoMap

m = MarimoMap()
m.add_overture("buildings", theme="buildings", bbox=(-0.14, 51.49, -0.07, 51.53))
m.add_fill_layer("buildings", color_by="height", colormap="Sunset2")
m
```

## How it reads the data

Overture's buildings theme is 2.5 billion rows across 512 parquet files. Two things make
that usable live:

**Coarse zooms render from a local tile pyramid**, built once over `bbox` by the ordinary
simplification pipeline and cached in `temp/{name}/`. This is the only part that downloads
anything.

**Close zooms stream straight from Overture.** Nothing full-resolution is stored locally,
and each render reads only the part files the viewport intersects — Overture's STAC
catalogue publishes a bounding box per file, so a London viewport touches 2 files of 512
(about 7 seconds, against 112 for a naive read of all of them). Your data is always current
with the release, and costs no disk.

The cutoff between the two is the top of the pyramid, **zoom 12** by default. Deeper tile
levels are close to full resolution — which is precisely what streaming already provides —
so building them mostly costs disk: capping a London places extract at z12 takes its cache
from ~115 MB to ~38 MB with nothing visibly different.

## Supported themes

| `theme` | default `type` | what it is |
|---|---|---|
| `buildings` | `building` | footprints with height, class and roof attributes |
| `places` | `place` | points of interest with category and confidence |
| `divisions` | `division_area` | administrative boundary polygons |
| `transportation` | `segment` | road and rail segments |
| `addresses` | `address` | address points |

Each theme's flattening projection and column roles live in
`mapso.map.sources.overture.schema.THEME_SPECS`. Adding a type is a dict entry, not code.

## Caching

The pyramid lives in one directory per source name, and uses the same build cache as every
other mapso source: it is reused only when the input data *and* the pipeline settings both
still match. For Overture the "input data" is the release, theme, bounding box and the exact
part files that box pulls — so a new release, a different bbox, a changed zoom cutoff, a
different simplification policy (including the global constants in `mapso.config`) all
rebuild. Tuning a render-time setting such as `max_stream_area` does not.

Pass `rebuild=True` to force a rebuild.

### Does caching mean I see stale data?

No. Two things keep you current:

- **Full-resolution features are never cached.** They stream from Overture on every render.
- **The tile cache is keyed by release.** `release` defaults to `"latest"`, re-resolved from
  Overture's STAC catalogue on *every* run (8 KB, ~0.03 s — never served from cache, or a
  new release would go unnoticed). When Overture cuts a new one, the cached pyramid no
  longer matches and is rebuilt automatically.

Within a release there is nothing to go stale: `release/2026-08-19.0/` is a fixed set of
files that never changes, which is exactly what makes caching safe here.

If the network is unavailable, catalogue reads fall back to the cached copy with a warning
rather than failing, so an offline rerun still works off whatever you last had.

Releases are cut roughly monthly and only the most recent couple stay on S3. Pin
`release="2026-08-19.0"` when you want a notebook to stay reproducible — but a pin stops
resolving once that release is pruned, so keep it current or leave it on `"latest"`.

## Zooming out

A viewport too wide to stream falls back to the finest local tile rather than scanning
hundreds of remote files. `source.streaming_blocked` tells you when that happened, so a UI
can prompt the user to zoom in:

```python
src = m.sources["buildings"]
if src.streaming_blocked:
    print("Zoom in to load full-detail buildings")
```

## Changing the split

`OvertureStorage` controls where each resolution's bytes come from:

```python
from mapso.map.sources.overture import OvertureStorage

m.add_overture(
    "places", theme="places", bbox=(-0.25, 51.44, 0.0, 51.56),
    storage=OvertureStorage(
        stream_cutoff_zoom=12,   # the default; None lets the policy choose
        full_res="remote",       # "local" also spills full resolution to disk
        tiles="local",           # "none" skips the pyramid and streams every zoom
    ),
)
```

`stream_cutoff_zoom` is the knob for disk. Raise it to trade cache size for fewer live
reads (useful if you expect to work offline or over a slow link), lower it to shrink the
cache further, or set `None` to let the simplification policy pick — which builds a much
deeper pyramid.

!!! note "One trade-off to know"
    Streaming full resolution costs the selective-filter fallback. Normally a filter that
    narrows to a single feature renders that feature exactly at any zoom, by reading the
    full-resolution data. When full resolution is remote and the viewport is too wide to
    stream, that read is blocked, so a very narrow filter shows the aggregated tile instead.
    `OvertureStorage(full_res="local")` restores the guarantee at the cost of disk.

## Attribution

Overture data is openly licensed but requires attribution — see
[their licensing page](https://docs.overturemaps.org/attribution/). Much of it derives from
OpenStreetMap and carries ODbL terms.
