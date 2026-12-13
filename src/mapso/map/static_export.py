"""
Static export: a source's vector tiles as ONE PMTiles file, and a plain HTML page that
shows it with MapLibre GL JS and the pmtiles protocol - a map with no Python behind it,
for any static host (GitHub Pages, S3, a CMS that takes a folder).

    m.export_pmtiles("quakes", "site/quakes.pmtiles")
    m.export_html("quakes", "site")          # site/index.html + site/quakes.pmtiles

The tiles are exactly the ones the live map serves (``TileMixin.tile_mvt``: the same
pyramid level per zoom, feature budget and MVT layers ``features`` / ``centroids``), so
the page's layers are the map's layers with only the source swapped. What a static page
gives up: no filters, controls or selections (nothing re-queries the data), no tiles
deeper than ``max_zoom`` (MapLibre over-zooms the last level), and no re-aggregation
for a zoom between pyramid levels.

Which tiles: every tile from ``min_zoom`` to ``max_zoom`` that a feature's bounding box
touches (computed in SQL over the full-resolution parquet), skipping the ones that encode
empty. The count is ESTIMATED first and the export refuses past ``max_tiles``: tile
counts grow 4x per zoom, so one zoom too many is the difference between seconds and
hours.

The ``pmtiles`` package (protomaps' reference writer) is an optional dependency,
imported only here.
"""

from __future__ import annotations

import gzip
import html
import json
import math
import os
import re
import time
from pathlib import Path

from mapso.logs import LOGGER
from mapso.map.config import TILE_FEATURE_BUDGET, TILE_MAX_ZOOM
from mapso.map.sources.parquet.storage import bbox_sql_from_numbers
from mapso.map.sources.parquet.tiles import _INTERNAL_COLUMNS, CENTROIDS_LAYER, FEATURES_LAYER

# web mercator's latitude limit: tiles end there
MAX_LAT = 85.0511287798066

# refuse an export estimated past this many tiles unless max_tiles= says otherwise. A tile
# takes ~5-50 ms to read and encode, so this is minutes, not hours.
DEFAULT_MAX_TILES = 20_000

# zooms written past the pyramid's top level by default. The first zoom past it already
# reads full resolution (every feature, unaggregated) and MapLibre over-zooms the last
# level from there - exact for points. Line and polygon vertices are quantised to the
# tile's 4096-unit grid, which over-zooming magnifies, so they get two more levels.
EXTRA_ZOOMS_POINTS = 1
EXTRA_ZOOMS_SHAPES = 3
# a source with no pyramid (every zoom reads full resolution) has no top level to go by
DEFAULT_MAX_ZOOM_NO_PYRAMID = 10  # lowered to fit max_tiles, see export_pmtiles

# pinned like the widget's own MapLibre (js/package.json)
MAPLIBRE_VERSION = "5.3.1"
PMTILES_JS_VERSION = "4.5.0"


def _import_pmtiles():
    try:
        from pmtiles.tile import Compression, TileType, zxy_to_tileid
        from pmtiles.writer import Writer
    except ImportError as err:  # pragma: no cover - depends on the environment
        raise ImportError(
            "export_pmtiles needs the 'pmtiles' package: pip install pmtiles "
            "(or uv add pmtiles)") from err
    return Writer, Compression, TileType, zxy_to_tileid


# ---- which tiles --------------------------------------------------------------------------

def _tx(lon: str, n: int) -> str:
    return f"least(greatest(floor(({lon} + 180.0) / 360.0 * {n}), 0), {n - 1})::BIGINT"


def _ty(lat: str, n: int) -> str:
    lat = f"radians(least(greatest({lat}, {-MAX_LAT}), {MAX_LAT}))"
    return (f"least(greatest(floor((1.0 - ln(tan({lat}) + 1.0 / cos({lat})) / pi()) / 2.0 * {n}), 0), "
            f"{n - 1})::BIGINT")


def _ranges_sql(from_sql: str, z: int) -> str:
    """The distinct tile ranges (x0..x1, y0..y1) of every feature's bounding box at zoom z."""
    n = 2 ** z
    return f"""
        SELECT DISTINCT {_tx('xmin', n)} AS x0, {_tx('xmax', n)} AS x1,
                        {_ty('ymax', n)} AS y0, {_ty('ymin', n)} AS y1
        FROM {from_sql}
        WHERE xmin IS NOT NULL AND ymax >= {-MAX_LAT} AND ymin <= {MAX_LAT}
    """


def _estimate(con, from_sql: str, z: int) -> tuple[int, int, int]:
    """(an upper bound on the occupied tiles at zoom z, the summed tiles of every feature
    range, the tiles of the data's whole extent)."""
    row = con.sql(f"""
        SELECT sum((x1 - x0 + 1) * (y1 - y0 + 1)), min(x0), max(x1), min(y0), max(y1)
        FROM ({_ranges_sql(from_sql, z)})
    """).fetchone()
    if row[0] is None:
        return 0, 0, 0
    summed = int(row[0])
    grid = (row[2] - row[1] + 1) * (row[4] - row[3] + 1)
    return min(summed, grid), summed, grid


def _enumerate(con, from_sql: str, z: int, summed: int, grid: int) -> list[tuple[int, int]]:
    """The (x, y) of every tile at zoom z that a feature's bounding box touches."""
    if summed > 20 * grid:  # heavily overlapping ranges: the extent's grid is cheaper
        x0, x1, y0, y1 = con.sql(f"SELECT min(x0), max(x1), min(y0), max(y1) FROM ({_ranges_sql(from_sql, z)})").fetchone()
        return [(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1)]
    return con.sql(f"""
        SELECT DISTINCT x, unnest(range(y0, y1 + 1)) AS y
        FROM (SELECT unnest(range(x0, x1 + 1)) AS x, y0, y1 FROM ({_ranges_sql(from_sql, z)}))
    """).fetchall()


def _occupancy_sql(source) -> str:
    """What the tile enumeration reads: the full-resolution parquet, whose bounding boxes
    cover every level's features. A source whose full resolution is not a local file or
    glob (Overture streams it) falls back to its finest pyramid level."""
    files = source.layout.parquet_files
    full = files.get("full")
    if isinstance(full, str) and (os.path.exists(full) or "*" in full or "://" in full):
        return source._read_sql(full)
    if source.layout.zoom_levels:
        return source._read_sql(files[max(source.layout.zoom_levels)])
    raise ValueError(f"{source.name!r} has no local data to export tiles from")


def default_max_zoom(source) -> int:
    """The deepest zoom export_pmtiles writes when not told: see EXTRA_ZOOMS_*."""
    layout = source.layout
    if not layout.zoom_levels or layout.max_zoom_simplified == 0:
        return DEFAULT_MAX_ZOOM_NO_PYRAMID
    extra = EXTRA_ZOOMS_POINTS if layout.is_point_like else EXTRA_ZOOMS_SHAPES
    return min(layout.max_zoom_simplified + extra, TILE_MAX_ZOOM)


# ---- metadata -----------------------------------------------------------------------------

def _field_type(type_name: str) -> str:
    t = type_name.upper()
    if t == "BOOLEAN":
        return "Boolean"
    if any(k in t for k in ("INT", "FLOAT", "DOUBLE", "DECIMAL", "REAL")):
        return "Number"
    return "String"


def _tile_fields(source, zooms, filter_for) -> dict[str, str]:
    """{property: TileJSON type} over the relations the tiles are encoded from - an
    aggregated level and full resolution carry different columns (n_geoms_aggregated,
    measure sums)."""
    bbox = bbox_sql_from_numbers(-180, -90, 180, 90)
    fields: dict[str, str] = {}
    plans = {source.path_for_zoom(z) for z in zooms}
    for path, is_raw in plans:
        flt, weight, raw = filter_for(0 if not is_raw else max(zooms))
        rel = source.build_relation(path, is_raw, bbox, flt, weight, raw, geometry="geom", labels=True)
        for col, typ in zip(rel.columns, rel.types, strict=True):
            if col not in _INTERNAL_COLUMNS:
                fields.setdefault(col, _field_type(str(typ)))
    return fields


def _data_bounds(con, from_sql: str) -> tuple[float, float, float, float]:
    w, s, e, n = con.sql(f"SELECT min(xmin), min(ymin), max(xmax), max(ymax) FROM {from_sql}").fetchone()
    if w is None:
        return -180.0, -MAX_LAT, 180.0, MAX_LAT
    return (max(w, -180.0), max(s, -MAX_LAT), min(e, 180.0), min(n, MAX_LAT))


def _fit_zoom(bounds, min_zoom: int, max_zoom: int) -> int:
    """About the zoom at which the bounds fill a ~1000px view (header's center zoom)."""
    w, s, e, n = bounds
    span = max(e - w, (n - s) * 1.5, 1e-6)
    return int(min(max(math.floor(math.log2(360.0 * 1000 / 512 / span)), min_zoom), max_zoom))


_LAYER_DESCRIPTIONS = {
    FEATURES_LAYER: "the features (lines and polygons clipped to the tile, buffered past its edge)",
    CENTROIDS_LAYER: "one point per feature, in the tile holding it (circle, heatmap and text layers)",
}


# ---- export -------------------------------------------------------------------------------

def export_pmtiles(m, name: str, path, min_zoom: int = 0, max_zoom: int | None = None, *,
                   filtered: bool = True, max_tiles: int = DEFAULT_MAX_TILES,
                   budget: int = TILE_FEATURE_BUDGET,
                   layers: tuple[str, ...] = (FEATURES_LAYER, CENTROIDS_LAYER),
                   columns=None) -> dict:
    """See Map.export_pmtiles. Returns a summary dict (path, tiles, bytes, zooms, ...)."""
    from mapso.map.config import FULL_RES_ZOOM
    from mapso.map.helpers import ensure_spatial
    from mapso.map.sources.parquet import ParquetSource

    source = m.sources.get(name)
    if not isinstance(source, ParquetSource):
        raise ValueError(f"{name!r} is not a built source (add_data / add_tiles)")
    Writer, Compression, TileType, zxy_to_tileid = _import_pmtiles()
    ensure_spatial(source.con)
    con = source.con

    layers = tuple(layers)
    if not layers or set(layers) - {FEATURES_LAYER, CENTROIDS_LAYER}:
        raise ValueError(f"layers must name {FEATURES_LAYER!r} and/or {CENTROIDS_LAYER!r}, not {layers!r}")
    chosen = max_zoom is not None
    if max_zoom is None:
        max_zoom = default_max_zoom(source)
    min_zoom, max_zoom = int(min_zoom), int(max_zoom)
    if not 0 <= min_zoom <= max_zoom <= 22:
        raise ValueError(f"need 0 <= min_zoom <= max_zoom <= 22, got {min_zoom}..{max_zoom}")
    occupancy = _occupancy_sql(source)
    estimates = {z: _estimate(con, occupancy, z) for z in range(min_zoom, max_zoom + 1)}
    if not chosen:
        # the default zoom is a guess, so it gives way to the tile cap: stop at the deepest
        # zoom that keeps the estimate within max_tiles (an explicit max_zoom raises)
        running = 0
        for z in range(min_zoom, max_zoom + 1):
            running += estimates[z][0]
            if running > max_tiles and z > min_zoom:
                LOGGER.info("export_pmtiles %r: default max_zoom %d lowered to %d (max_tiles=%d)",
                            name, max_zoom, z - 1, max_tiles)
                max_zoom = z - 1
                break
    zooms = list(range(min_zoom, max_zoom + 1))
    estimates = {z: estimates[z] for z in zooms}

    def filter_for(z):
        """(tile filter, time weight, raw filter) at zoom z - the tile handler's SQL, or
        none of it for an unfiltered snapshot."""
        if not filtered:
            return "", "1.0", ""
        return (m._build_source_filter_sql(name, z), m._build_time_weight_sql(name, z),
                m._build_source_filter_sql(name, FULL_RES_ZOOM))

    # 1. refuse before any tile is encoded
    total = sum(e[0] for e in estimates.values())
    if total > max_tiles:
        per_zoom = ", ".join(f"z{z}: {e[0]:,}" for z, e in estimates.items() if e[0])
        raise ValueError(
            f"export_pmtiles {name!r}: about {total:,} tiles for zooms {min_zoom}-{max_zoom} "
            f"({per_zoom}), over max_tiles={max_tiles:,}. Each zoom has up to 4x the tiles of "
            f"the one before: lower max_zoom (MapLibre over-zooms the last level; the "
            f"pyramid's top level is z{source.layout.max_zoom_simplified}), or pass a larger "
            f"max_tiles= if you mean it (at ~5-50 ms a tile)."
        )

    # 2. encode, in tile-id order (a clustered archive)
    tiles = []
    for z in zooms:
        tiles += [(z, x, y) for x, y in _enumerate(con, occupancy, z, *estimates[z][1:])]
    tiles.sort(key=lambda t: zxy_to_tileid(*t))
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()
    written, raw_bytes, written_zooms = 0, 0, set()
    tmp = out.with_suffix(out.suffix + ".part")
    try:
        with open(tmp, "wb") as f:
            writer = Writer(f)
            for i, (z, x, y) in enumerate(tiles):
                flt, weight, raw = filter_for(z)
                mvt = source.tile_mvt(z, x, y, flt, weight, raw, budget=budget, layers=layers, columns=columns)
                if mvt:
                    writer.write_tile(zxy_to_tileid(z, x, y), gzip.compress(mvt, mtime=0))
                    written += 1
                    raw_bytes += len(mvt)
                    written_zooms.add(z)
                if (i + 1) % 1000 == 0:
                    LOGGER.info("export_pmtiles %r: %d/%d tiles (%.1fs)", name, i + 1, len(tiles),
                                time.perf_counter() - t0)
            if not written:
                raise ValueError(f"export_pmtiles {name!r}: every tile is empty (filters keep no rows?)")

            bounds = _data_bounds(con, occupancy)
            lo, hi = min(written_zooms), max(written_zooms)
            center_zoom = _fit_zoom(bounds, lo, hi)
            fields = _tile_fields(source, zooms, filter_for)
            if columns is not None:
                keep = {*columns, "n_geoms_aggregated", "geom_type"}
                fields = {k: v for k, v in fields.items() if k in keep}
            active = [] if not filtered else [
                {"name": key, "column": f.column, "type": type(f).__name__}
                for key, f in m.filters.get(name, {}).items()
                if not f.client_side and not f.is_noop()
            ]
            metadata = {
                "name": name,
                "format": "pbf",
                "type": "overlay",
                "generator": "mapso export_pmtiles",
                "bounds": list(bounds),
                "center": [(bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2, center_zoom],
                "minzoom": lo,
                "maxzoom": hi,
                "vector_layers": [
                    {"id": layer, "fields": fields, "minzoom": lo, "maxzoom": hi,
                     "description": _LAYER_DESCRIPTIONS[layer]}
                    for layer in (FEATURES_LAYER, CENTROIDS_LAYER) if layer in layers
                ],
                "mapso": {"source": name, "filtered": filtered, "filters": active,
                          "pyramid_max_zoom": source.layout.max_zoom_simplified},
            }
            e7 = lambda v: int(round(v * 10_000_000))  # noqa: E731
            writer.finalize({
                "tile_type": TileType.MVT,
                "tile_compression": Compression.GZIP,
                "min_lon_e7": e7(bounds[0]), "min_lat_e7": e7(bounds[1]),
                "max_lon_e7": e7(bounds[2]), "max_lat_e7": e7(bounds[3]),
                "center_zoom": center_zoom,
                "center_lon_e7": e7((bounds[0] + bounds[2]) / 2),
                "center_lat_e7": e7((bounds[1] + bounds[3]) / 2),
            }, metadata)
    except BaseException:
        tmp.unlink(missing_ok=True)  # no half-written archive left behind
        raise
    os.replace(tmp, out)
    summary = {"path": str(out), "tiles": written, "candidates": len(tiles), "estimate": total,
               "bytes": out.stat().st_size, "mvt_bytes": raw_bytes, "min_zoom": lo, "max_zoom": hi,
               "bounds": bounds, "filtered": filtered, "seconds": round(time.perf_counter() - t0, 2)}
    LOGGER.info("export_pmtiles %r -> %s: %d tiles (z%d-%d), %.1f MB in %.1fs", name, out, written,
                lo, hi, summary["bytes"] / 1e6, summary["seconds"])
    return summary


# ---- the page -----------------------------------------------------------------------------

def _layer_specs(m, name: str, source_id: str) -> tuple[list[dict], dict[str, str]]:
    """The MapLibre layer specs (and tooltip templates) of a source's layers, pointed at
    the PMTiles source. Built from the layers themselves (current style, visibility and
    client-side filters), so no widget needs to exist."""
    from mapso.map.layers.layer import Layer

    specs, tooltips = [], {}
    for layer in m.layers.get(name, {}).values():
        if not isinstance(layer, Layer):
            continue
        spec = layer.to_maplibre()
        spec = spec.to_dict() if hasattr(spec, "to_dict") else dict(spec)
        spec = {k: v for k, v in spec.items() if v is not None}
        spec["source"] = source_id
        spec["source-layer"] = CENTROIDS_LAYER if layer.use_centroid else FEATURES_LAYER
        specs.append(spec)
        template = m._tooltip_template(layer)
        if template:
            tooltips[spec["id"]] = template
    return specs, tooltips


_TEMPLATE_FIELD = re.compile(r"\{\{\s*([^}]+?)\s*\}\}")


def _referenced_columns(specs: list[dict], templates: dict[str, str]) -> set[str]:
    """The feature properties a set of layer specs and tooltip templates read: every
    ["get", col] / ["has", col] in a paint, layout or filter expression, and every
    {{ col }} in a template."""
    found: set[str] = set()

    def walk(node):
        if isinstance(node, list):
            if len(node) >= 2 and node[0] in ("get", "has", "!has") and isinstance(node[1], str):
                found.add(node[1])
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            for value in node.values():
                walk(value)

    for spec in specs:
        walk([spec.get("paint"), spec.get("layout"), spec.get("filter")])
    for template in templates.values():
        found.update(_TEMPLATE_FIELD.findall(template))
    return found


_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<link rel="icon" href="data:,">
<link rel="stylesheet" href="https://unpkg.com/maplibre-gl@{maplibre}/dist/maplibre-gl.css">
<script src="https://unpkg.com/maplibre-gl@{maplibre}/dist/maplibre-gl.js"></script>
<script src="https://unpkg.com/pmtiles@{pmtiles}/dist/pmtiles.js"></script>
<style>
  html, body, #map {{ margin: 0; height: 100%; }}
  .mapso-tooltip .maplibregl-popup-content {{ padding: 6px 8px; font: 12px/1.35 system-ui, sans-serif; }}
  table.mapso-tt {{ border-collapse: collapse; }}
  table.mapso-tt th {{ text-align: left; font-weight: 500; opacity: .7; padding-right: 10px; }}
  table.mapso-tt td {{ text-align: right; }}
</style>
</head>
<body>
<div id="map"></div>
<script type="application/json" id="mapso-config">{config}</script>
<script>
// Written by mapso's Map.export_html: plain MapLibre GL JS reading PMTiles files over
// HTTP range requests. Serve this folder from any static host that supports Range.
const cfg = JSON.parse(document.getElementById("mapso-config").textContent);
const protocol = new pmtiles.Protocol();
maplibregl.addProtocol("pmtiles", protocol.tile);
const dark = cfg.styles && window.matchMedia("(prefers-color-scheme: dark)").matches;
const map = new maplibregl.Map({{
  container: "map",
  style: cfg.styles ? (dark ? cfg.styles.dark : cfg.styles.light) : cfg.style,
  ...(cfg.bounds ? {{ bounds: cfg.bounds, fitBoundsOptions: {{ padding: 24 }} }}
                : {{ center: cfg.center, zoom: cfg.zoom }}),
}});
window.map = map;
map.addControl(new maplibregl.NavigationControl());
map.addControl(new maplibregl.FullscreenControl());
map.on("style.load", () => {{ if (cfg.projection) map.setProjection({{ type: cfg.projection }}); }});
const escape = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({{
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }})[c]);
const show = (v) => typeof v === "number" && !Number.isInteger(v) ? +v.toPrecision(6) : v;
map.on("load", () => {{
  for (const [id, file] of Object.entries(cfg.sources)) {{
    map.addSource(id, {{ type: "vector", url: "pmtiles://" + new URL(file, location.href).href }});
  }}
  for (const layer of cfg.layers) map.addLayer(layer);
  const popup = new maplibregl.Popup({{ closeButton: false, closeOnClick: false, className: "mapso-tooltip" }});
  for (const [id, template] of Object.entries(cfg.tooltips)) {{
    map.on("mousemove", id, (e) => {{
      const props = e.features[0].properties;
      map.getCanvas().style.cursor = "pointer";
      popup.setLngLat(e.lngLat)
        .setHTML(template.replace(/\\{{\\{{\\s*([^}}]+?)\\s*\\}}\\}}/g, (_, k) => escape(show(props[k]))))
        .addTo(map);
    }});
    map.on("mouseleave", id, () => {{ map.getCanvas().style.cursor = ""; popup.remove(); }});
  }}
}});
</script>
</body>
</html>
"""


def export_html(m, names, directory, *, title: str | None = None, tooltips: bool = True,
                **pmtiles_options) -> dict:
    """See Map.export_html. Returns {"index": path, "pmtiles": {name: summary}}."""
    from mapso.map.helpers import basemap_style_url

    names = [names] if isinstance(names, str) else list(names)
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    summaries, sources, layers, tips, boxes = {}, {}, [], {}, []
    for name in names:
        file = f"{name}.pmtiles"
        source_id = f"{name}_pmtiles"
        specs, templates = _layer_specs(m, name, source_id)
        if not specs:
            raise ValueError(f"export_html: {name!r} has no layers to draw (add_layer first)")
        templates = templates if tooltips else {}
        # write only what the page reads: the MVT layers its layers draw from, and the
        # properties their styles, filters and tooltips name (the tiles shrink a lot)
        options = {"layers": tuple(dict.fromkeys(s["source-layer"] for s in specs)),
                   "columns": sorted(_referenced_columns(specs, templates)), **pmtiles_options}
        summaries[name] = export_pmtiles(m, name, out / file, **options)
        boxes.append(summaries[name]["bounds"])
        sources[source_id] = file
        layers += specs
        tips.update(templates)
    bounds = list(getattr(m, "bounds", None) or (
        min(b[0] for b in boxes), min(b[1] for b in boxes),
        max(b[2] for b in boxes), max(b[3] for b in boxes)))
    pair = getattr(m, "theme_pair", None)
    config = {
        "style": basemap_style_url(m.theme),
        "styles": {"light": basemap_style_url(pair[0]), "dark": basemap_style_url(pair[1])} if pair else None,
        "projection": "globe" if getattr(m, "globe", False) else "mercator",
        # fitting a near-world extent shrinks a globe to a dot: open on a centre instead
        **({"bounds": [[bounds[0], bounds[1]], [bounds[2], bounds[3]]]} if bounds[2] - bounds[0] < 120
           else {"bounds": None, "center": [(bounds[0] + bounds[2]) / 2, 20.0], "zoom": 1.2}),
        "sources": sources,
        "layers": layers,
        "tooltips": tips,
    }
    page = _PAGE.format(
        title=html.escape(title or ", ".join(names)),
        maplibre=MAPLIBRE_VERSION, pmtiles=PMTILES_JS_VERSION,
        # "</" would end the <script> element early
        config=json.dumps(config, default=str).replace("</", "<\\/"),
    )
    index = out / "index.html"
    index.write_text(page)
    LOGGER.info("export_html %s -> %s", names, index)
    return {"index": str(index), "pmtiles": summaries}
