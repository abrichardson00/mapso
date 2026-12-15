// mapso map widget front end (an anywidget ESM module).
//
// Two rules make it robust to WHEN and WHERE a host mounts it (a notebook output, a
// marimo-studio view, a re-mount after a rebuild, two views of the same model at once):
//
// 1. The MapLibre map is created only once its container is in the document AND has a
//    real size. MapLibre measures the container in its constructor; a detached or not yet
//    laid out container gives it 0x0 (and a 400x300 fallback canvas) that its own
//    ResizeObserver never corrects. Our observer creates the map on the first non-zero
//    size and calls map.resize() on every later change.
//
// 2. Python owns the map's state (sources incl. their current data, layers, tooltips,
//    projection, controls, draw). Each mounted view asks for it once its style has loaded
//    ("ready", tagged with a per-view id) and Python answers with a full snapshot. After
//    that, incremental "op" messages keep it in step. Ops that arrive before a view's
//    snapshot are dropped - the snapshot is computed after them, so it already holds
//    their effect. Nothing is ever only in a one-off message.

import maplibregl from "maplibre-gl";
import MapboxDraw from "@mapbox/mapbox-gl-draw";

// mapbox-gl-draw targets mapbox-gl's class names; point it at MapLibre's.
MapboxDraw.constants.classes.CANVAS = "maplibregl-canvas";
MapboxDraw.constants.classes.CONTROL_BASE = "maplibregl-ctrl";
MapboxDraw.constants.classes.CONTROL_PREFIX = "maplibregl-ctrl-";
MapboxDraw.constants.classes.CONTROL_GROUP = "maplibregl-ctrl-group";
MapboxDraw.constants.classes.ATTRIBUTION = "maplibregl-ctrl-attrib";

const CONTROLS = {
  FullscreenControl: maplibregl.FullscreenControl,
  NavigationControl: maplibregl.NavigationControl,
  ScaleControl: maplibregl.ScaleControl,
  GeolocateControl: maplibregl.GeolocateControl,
  GlobeControl: maplibregl.GlobeControl,
};

// "ready" is repeated until a snapshot arrives, in case one is lost. Python answers each
// view once, so repeats queued behind a long build cost a few bytes, not a snapshot each.
const READY_RETRY_MS = 5000;
const READY_MAX_TRIES = 12;

const escapeHtml = (value) =>
  String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");

/** A tooltip value: a fractional number (a per-bin mean, a float column) is trimmed to 6
 * significant digits rather than shown as 2.7333333333333334; anything else as it is. */
const formatValue = (value) =>
  typeof value === "number" && Number.isFinite(value) && !Number.isInteger(value)
    ? String(Number(value.toPrecision(6)))
    : value;

/** Render a `{{ column }}` template against a feature's properties (values escaped). */
const renderTemplate = (template, properties) =>
  template.replace(/{{\s*([^{}]+?)\s*}}/g, (_, key) => escapeHtml(formatValue(properties?.[key])));

// ---- light / dark ----------------------------------------------------------------
//
// Map(theme="auto") gives the widget a {"light", "dark"} pair of basemaps: each view shows
// the one for ITS page's scheme and swaps it when the page's scheme changes (a marimo
// notebook's theme, a docs site's toggle). The scheme is read from what hosts set: a
// `dark`/`light` class (marimo, a Studio view), Zensical's data-md-color-scheme,
// JupyterLab's data-jp-theme-light, a data-theme attribute, then the root's color-scheme,
// then the OS preference.

const schemeOf = (node) => {
  if (!node) return null;
  const cls = node.classList;
  if (cls.contains("dark") || cls.contains("dark-theme")) return "dark";
  if (cls.contains("light") || cls.contains("light-theme")) return "light";
  const md = node.getAttribute("data-md-color-scheme");
  if (md) return md === "slate" ? "dark" : "light";
  const jp = node.getAttribute("data-jp-theme-light");
  if (jp) return jp === "false" ? "dark" : "light";
  const theme = node.getAttribute("data-theme");
  if (theme === "dark" || theme === "light") return theme;
  return null;
};

const pageScheme = () => {
  // the ROOT decides: its class/attributes, then its color-scheme. Only then the body -
  // marimo leaves a `dark` class on <body> from load (the OS scheme) while a Studio view
  // toggles <html>, so reading the body first pinned a dark page start to dark.
  const html = document.documentElement;
  const marked = schemeOf(html);
  if (marked) return marked;
  const declared = getComputedStyle(html).colorScheme;
  if (declared === "dark" || declared === "light") return declared;
  const body = schemeOf(document.body);
  if (body) return body;
  return globalThis.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light";
};

/** Call `onChange` whenever the page's scheme may have changed; returns a stop function. */
const watchScheme = (onChange) => {
  const observer = new MutationObserver(onChange);
  const attributeFilter = ["class", "style", "data-md-color-scheme", "data-jp-theme-light", "data-theme"];
  observer.observe(document.documentElement, { attributes: true, attributeFilter });
  if (document.body) observer.observe(document.body, { attributes: true, attributeFilter });
  const media = globalThis.matchMedia?.("(prefers-color-scheme: dark)");
  media?.addEventListener("change", onChange);
  return () => {
    observer.disconnect();
    media?.removeEventListener("change", onChange);
  };
};

const newViewId = () =>
  globalThis.crypto?.randomUUID?.() ?? Math.random().toString(36).slice(2);

// ---- vector tiles served by Python ------------------------------------------------
//
// A vector source whose tiles are `mapso://<source>/{z}/{x}/{y}?v=<n>` is answered by the
// kernel (MapWidget.tile_handler -> ST_AsMVT) over this widget's comm: no HTTP server, so
// it works wherever the widget does (Jupyter, marimo, marimo-studio, and a Pyodide kernel).
// MapLibre's protocol registry is global to the page while the comm is per view, so each
// view rewrites its sources' URLs to `mapso://<view id>/<source>/...` and the one handler
// routes a request to the view that made it.
const TILE_SCHEME = "mapso";
const tileRequesters = new Map(); // view id -> (url, source, z, x, y, abortController) => Promise<ArrayBuffer>
// tiles a view keeps (as promises, so concurrent asks share one request): MapLibre asks for
// the same tile once per visible world copy at low zoom, and again on panning back
const TILE_MEMO_SIZE = 64;
let protocolRegistered = false;

const registerTileProtocol = () => {
  if (protocolRegistered) return;
  protocolRegistered = true;
  maplibregl.addProtocol(TILE_SCHEME, async (params, abortController) => {
    // mapso://<view>/<source>/<z>/<x>/<y>?v=<n>
    const path = params.url.slice(`${TILE_SCHEME}://`.length).split("?")[0];
    const [view, source, z, x, y] = path.split("/");
    const request = tileRequesters.get(view);
    if (request === undefined) throw new Error(`[mapso] no view ${view} for tile ${params.url}`);
    const data = await request(params.url, decodeURIComponent(source), Number(z), Number(x), Number(y),
                               abortController);
    return { data };
  });
};

const isServedTiles = (spec) =>
  spec?.type === "vector" && (spec.tiles ?? []).some((t) => t.startsWith(`${TILE_SCHEME}://`));

/** A comm reply buffer (DataView, typed array or ArrayBuffer) as its own ArrayBuffer. */
const toArrayBuffer = (buf) => {
  if (buf === undefined || buf === null) return new ArrayBuffer(0);
  if (buf instanceof ArrayBuffer) return buf;
  return buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
};

function render({ model, el }) {
  const viewId = newViewId();
  const container = document.createElement("div");
  container.className = "mapso-map";
  container.style.width = "100%";
  // the map's height is Python's (Map(height=...)) unless the HOST page sets
  // --mapso-map-height: a Studio view sizes its map in its own CSS, where the layout is
  // (custom properties inherit into the widget's shadow root)
  const mapHeight = () => `var(--mapso-map-height, ${model.get("height")})`;
  container.style.height = mapHeight();
  // the hook the tooltip CSS is scoped to: Map(tooltip_style=...) restyles THIS map only
  container.dataset.mapsoView = viewId;
  el.appendChild(container);
  // Map(tooltip_style=...) as CSS (mapso.widget.widget.tooltip_css), nested under this
  // view's container. A <style> next to the map: in a shadow root (marimo) it stays there.
  const tooltipStyle = document.createElement("style");
  el.appendChild(tooltipStyle);
  const applyTooltipCss = () => {
    const css = model.get("tooltip_css") ?? "";
    tooltipStyle.textContent = css ? `.mapso-map[data-mapso-view="${viewId}"] {\n${css}\n}` : "";
  };
  applyTooltipCss();
  model.on("change:tooltip_css", applyTooltipCss);

  let map = null;
  let draw = null;
  let projectionType = null; // re-applied after a basemap swap
  let basemapStyle = null; // the style URL showing, when the basemap follows the page
  let basemapIds = null; // the current basemap's own {sources, layers}: what a swap replaces
  let stopWatchingScheme = null;
  let synced = false;
  let readyTimer = null;
  const controlsAdded = new Set();
  const tooltips = new Map(); // layer id -> template
  // width is the stylesheet's (--mapso-tooltip-max-width), not MapLibre's inline 240px
  const popup = new maplibregl.Popup({
    closeButton: false, closeOnClick: false, className: "mapso-tooltip", maxWidth: "none",
  });

  const log = (...args) => console.debug("[mapso]", ...args);

  // vector tiles: requests in flight, answered by "tile" messages (see onMessage)
  let tileSeq = 0;
  const pendingTiles = new Map(); // request id -> {resolve, reject}
  registerTileProtocol();
  const tileMemo = new Map(); // tile url (incl. its version) -> Promise<ArrayBuffer>
  const fetchTile = (url, source, z, x, y) => {
    let tile = tileMemo.get(url);
    if (tile === undefined) {
      tile = new Promise((resolve, reject) => {
        const id = `${viewId}:${tileSeq++}`;
        pendingTiles.set(id, { resolve, reject });
        model.send({ type: "tile", id, source, z, x, y });
      });
      tile.catch(() => tileMemo.delete(url));
      tileMemo.set(url, tile);
      while (tileMemo.size > TILE_MEMO_SIZE) tileMemo.delete(tileMemo.keys().next().value);
    }
    return tile;
  };
  tileRequesters.set(viewId, (url, source, z, x, y, abortController) =>
    new Promise((resolve, reject) => {
      let settled = false;
      const settle = (fn, value) => {
        if (settled) return;
        settled = true;
        fn(value);
      };
      // an abort only releases MapLibre: the shared request still completes and is kept
      abortController?.signal?.addEventListener("abort", () =>
        settle(reject, new DOMException("tile request aborted", "AbortError")));
      // a COPY each time: MapLibre transfers the buffer to its worker, which detaches it
      fetchTile(url, source, z, x, y).then((buf) => settle(resolve, buf.slice(0)), (err) => settle(reject, err));
    }));
  const viewTiles = (tiles) =>
    tiles.map((t) => t.replace(`${TILE_SCHEME}://`, `${TILE_SCHEME}://${viewId}/`));
  const forView = (spec) => (isServedTiles(spec) ? { ...spec, tiles: viewTiles(spec.tiles) } : spec);

  // ---- python -> map --------------------------------------------------------------

  const upsertSource = (id, spec) => {
    const existing = map.getSource(id);
    if (existing === undefined) map.addSource(id, forView(spec));
    else if (spec.type === "geojson" && existing.setData) existing.setData(spec.data);
    else if (isServedTiles(spec) && existing.setTiles) existing.setTiles(viewTiles(spec.tiles));
  };

  const upsertLayer = (layer, beforeId) => {
    if (map.getLayer(layer.id) === undefined) {
      map.addLayer(layer, beforeId ?? undefined);
      return;
    }
    for (const [k, v] of Object.entries(layer.paint ?? {})) map.setPaintProperty(layer.id, k, v);
    for (const [k, v] of Object.entries(layer.layout ?? {})) map.setLayoutProperty(layer.id, k, v);
    map.setFilter(layer.id, layer.filter ?? null);
  };

  // handlers are bound once per layer id and read the CURRENT template, so a layer that is
  // replaced under the same id (a type switch) or loses its tooltip needs no rebinding
  const tooltipBound = new Set();
  const setTooltip = (layerId, template) => {
    tooltips.set(layerId, template);
    if (tooltipBound.has(layerId)) return;
    tooltipBound.add(layerId);
    map.on("mousemove", layerId, (e) => {
      const feature = e.features?.[0];
      const template = tooltips.get(layerId);
      if (feature === undefined || template === undefined) return;
      map.getCanvas().style.cursor = "pointer";
      popup
        .setLngLat(e.lngLat)
        .setHTML(renderTemplate(template, feature.properties))
        .addTo(map);
    });
    map.on("mouseleave", layerId, () => {
      map.getCanvas().style.cursor = "";
      popup.remove();
    });
  };

  const addControl = ({ type, options, position }) => {
    const key = `${type}:${position}`;
    if (controlsAdded.has(key) || CONTROLS[type] === undefined) return;
    controlsAdded.add(key);
    map.addControl(new CONTROLS[type](options ?? {}), position ?? "top-right");
  };

  const addDraw = ({ options, position }) => {
    if (draw !== null) return;
    draw = new MapboxDraw(options ?? {});
    map.addControl(draw, position ?? "top-left");
  };

  const OPS = {
    setProjection: (type) => {
      projectionType = type;
      map.setProjection({ type });
    },
    addSource: (id, spec) => upsertSource(id, spec),
    addLayer: (layer, beforeId) => upsertLayer(layer, beforeId),
    setData: (id, data) => map.getSource(id)?.setData(data),
    setTiles: (id, tiles) => map.getSource(id)?.setTiles(viewTiles(tiles)),
    setPaintProperty: (id, prop, value) => map.setPaintProperty(id, prop, value),
    setLayoutProperty: (id, prop, value) => map.setLayoutProperty(id, prop, value),
    setFilter: (id, filter) => map.setFilter(id, filter ?? null),
    setTooltip: (id, template) => setTooltip(id, template),
    removeTooltip: (id) => {
      tooltips.delete(id);
      popup.remove();
    },
    removeLayer: (id) => {
      if (map.getLayer(id) !== undefined) map.removeLayer(id);
    },
    addControl: (control) => addControl(control),
    addDraw: (spec) => addDraw(spec),
  };

  let swapping = false; // a basemap swap is loading its style: ops wait for it
  const heldOps = [];
  const applyOp = (op, args) => {
    if (swapping) {
      heldOps.push([op, args]);
      return;
    }
    try {
      OPS[op]?.(...args);
    } catch (err) {
      console.error(`[mapso] op ${op} failed`, err);
    }
  };

  const applySnapshot = (state) => {
    if (state.projection) applyOp("setProjection", [state.projection]);
    for (const control of state.controls ?? []) applyOp("addControl", [control]);
    if (state.draw) applyOp("addDraw", [state.draw]);
    for (const [id, spec] of Object.entries(state.sources ?? {})) applyOp("addSource", [id, spec]);
    for (const layer of state.layers ?? []) applyOp("addLayer", [layer]);
    for (const [id, template] of Object.entries(state.tooltips ?? {})) {
      applyOp("setTooltip", [id, template]);
    }
    // a re-mounted view picks up where the last one was: drawn shapes and camera
    if (draw !== null && state.draw_collection?.features?.length) {
      try {
        draw.set(state.draw_collection);
      } catch (err) {
        console.error("[mapso] restoring drawn features failed", err);
      }
    }
    const view = state.view;
    if (view?.center && typeof view.zoom === "number") {
      map.jumpTo({ center: view.center, zoom: view.zoom, bearing: view.bearing ?? 0, pitch: view.pitch ?? 0 });
    }
  };

  const onMessage = (msg, buffers) => {
    if (msg?.type === "tile") {
      // every view hears every reply; only the asking view has the id pending
      const pending = pendingTiles.get(msg.id);
      if (pending === undefined) return;
      pendingTiles.delete(msg.id);
      if (msg.error) {
        console.error("[mapso] tile failed:", msg.error);
        pending.resolve(new ArrayBuffer(0)); // an empty tile, rather than MapLibre retrying
      } else {
        pending.resolve(toArrayBuffer(buffers?.[0]));
      }
      return;
    }
    if (map === null || msg === null || typeof msg !== "object") return;
    if (msg.type === "snapshot") {
      if (msg.view !== viewId || synced) return; // another view's answer, or a repeat
      clearInterval(readyTimer);
      log("snapshot", Object.keys(msg.state.sources ?? {}).length, "sources");
      applySnapshot(msg.state);
      synced = true;
    } else if (msg.type === "op" && synced) {
      applyOp(msg.op, msg.args ?? []);
    }
  };
  model.on("msg:custom", onMessage);

  const requestSnapshot = () => {
    let tries = 0;
    const ask = () => {
      if (synced || tries++ >= READY_MAX_TRIES) return clearInterval(readyTimer);
      model.send({ type: "ready", view: viewId });
    };
    ask();
    readyTimer = setInterval(ask, READY_RETRY_MS);
  };

  // ---- map -> python --------------------------------------------------------------

  const sendViewState = () => {
    const b = map.getBounds();
    const c = map.getCenter();
    model.set("view_state", {
      center: { lng: c.lng, lat: c.lat },
      zoom: map.getZoom(),
      bounds: {
        _sw: { lng: b.getWest(), lat: b.getSouth() },
        _ne: { lng: b.getEast(), lat: b.getNorth() },
      },
      bearing: map.getBearing(),
      pitch: map.getPitch(),
    });
    model.save_changes();
  };

  const wireInteractions = () => {
    map.on("moveend", sendViewState);
    map.on("click", (e) => {
      // a click that is part of drawing (each vertex of a polygon, the double click that
      // finishes it, editing one) or lands on a drawn shape (selecting it) is the draw
      // tool's, not a click on the data: sending it made a click selection fire on every
      // vertex
      if (draw && (draw.getMode() !== "simple_select" || draw.getFeatureIdsAt(e.point).length)) return;
      model.set("clicked", { lng: e.lngLat.lng, lat: e.lngLat.lat });
      model.save_changes();
    });
    const drawEvents = {
      "draw.create": "draw_features_created",
      "draw.update": "draw_features_updated",
      "draw.delete": "draw_features_deleted",
    };
    for (const [event, trait] of Object.entries(drawEvents)) {
      map.on(event, (e) => {
        model.set("draw_feature_collection_all", draw?.getAll() ?? {});
        model.set(trait, e.features);
        model.save_changes();
      });
    }
    map.on("draw.selectionchange", (e) => {
      model.set("draw_features_selected", e.features);
      model.save_changes();
    });
  };

  // The browser can drop a page's WebGL context - the display sleeping, the GPU process
  // restarting, a backgrounded tab under memory pressure - and give it back later.
  // MapLibre 5.3 then builds a new painter but keeps its loaded tiles, image atlas and
  // projection meshes, all of which belonged to the old context: the map stays blank
  // (basemap and data), i.e. "the data disappeared after a while". Dropping them makes
  // the next frame load everything again: the basemap from the network, a GeoJSON source
  // from the data its worker still holds, mapso:// vector tiles from Python.
  // sourceCaches / clearTiles / _setProjectionInternal / _update are internals, so each
  // is checked; re-check this after a MapLibre upgrade.
  const reloadAfterContextLoss = () => {
    const style = map?.style;
    if (!style) return;
    log("webgl context restored: reloading tiles");
    for (const cache of Object.values(style.sourceCaches ?? {})) cache.clearTiles?.();
    if (style.imageManager) style.imageManager.atlasTexture = null;
    // the projection caches tile meshes on the GPU too (the globe's above all): without a
    // fresh one, every layer drawn through those meshes - the whole basemap - stays blank
    const projection = style.projection?.name;
    if (projection && typeof style._setProjectionInternal === "function") {
      style._setProjectionInternal(projection);
    }
    if (typeof map._update === "function") map._update(true);
    else map.triggerRepaint();
  };

  // ---- basemap that follows the page's scheme ----------------------------------------

  const basemapFor = (scheme) => {
    const pair = model.get("basemaps") ?? {};
    return pair.light && pair.dark ? pair[scheme] : null;
  };

  const rememberBasemap = (style) => {
    basemapIds = {
      sources: new Set(Object.keys(style?.sources ?? {})),
      layers: new Set((style?.layers ?? []).map((l) => l.id)),
    };
  };

  // Swap the basemap in place. setStyle replaces the WHOLE style, so everything that is not
  // the old basemap's - mapso's sources and layers (GeoJSON data and comm-served tiles
  // included) and mapbox-gl-draw's - is carried into the new one, on top of its layers.
  // Tooltips and draw keep working: their handlers look layers and sources up by id.
  const swapBasemap = () => {
    const url = basemapFor(pageScheme());
    if (map === null || url === null || url === basemapStyle || basemapIds === null) return;
    basemapStyle = url;
    const old = basemapIds;
    log("basemap ->", url);
    map.setStyle(url, {
      diff: false,
      transformStyle: (previous, next) => {
        rememberBasemap(next);
        const sources = { ...next.sources };
        for (const [id, spec] of Object.entries(previous?.sources ?? {})) {
          if (!old.sources.has(id)) sources[id] = spec;
        }
        const ours = (previous?.layers ?? []).filter((l) => !old.layers.has(l.id));
        return { ...next, sources, layers: [...next.layers, ...ours] };
      },
    });
    // the projection belongs to the style: put ours back once the new one is in
    swapping = true;
    map.once("style.load", () => {
      swapping = false;
      if (projectionType) map.setProjection({ type: projectionType });
      for (const [op, args] of heldOps.splice(0)) applyOp(op, args);
    });
  };

  const createMap = () => {
    const options = { ...model.get("map_options"), container };
    basemapStyle = basemapFor(pageScheme());
    if (basemapStyle !== null) options.style = basemapStyle;
    map = new maplibregl.Map(options);
    // for scripts driving a page (scripts/gallery_shots.py frames the docs gallery's
    // pictures with it): the element's MapLibre map, not part of any API
    container.mapsoMap = map;
    wireInteractions();
    map.on("error", (e) => console.error("[mapso] maplibre error", e.error?.message ?? e));
    map.on("webglcontextrestored", reloadAfterContextLoss);
    map.once("load", () => {
      log("map loaded");
      rememberBasemap(map.getStyle()); // before anything of ours is added
      stopWatchingScheme = watchScheme(swapBasemap);
      map.resize();
      sendViewState();
      requestSnapshot();
    });
    log("map created", container.clientWidth, "x", container.clientHeight);
  };

  // ---- sizing ---------------------------------------------------------------------

  const hasSize = () => container.isConnected && container.clientWidth > 0 && container.clientHeight > 0;
  const observer = new ResizeObserver(() => {
    if (map === null) {
      if (hasSize()) createMap();
    } else {
      map.resize();
    }
  });
  observer.observe(container);
  // the observer's first callback covers an already-sized container, but check now too
  if (hasSize()) createMap();

  const onHeight = () => {
    container.style.height = mapHeight();
  };
  model.on("change:height", onHeight);

  return () => {
    tileRequesters.delete(viewId);
    for (const { reject } of pendingTiles.values()) reject(new DOMException("view closed", "AbortError"));
    pendingTiles.clear();
    clearInterval(readyTimer);
    observer.disconnect();
    model.off("msg:custom", onMessage);
    model.off("change:height", onHeight);
    model.off("change:tooltip_css", applyTooltipCss);
    stopWatchingScheme?.();
    popup.remove();
    map?.remove();
    map = null;
  };
}

export default { render };
