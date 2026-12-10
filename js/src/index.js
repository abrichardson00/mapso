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

/** Render a `{{ column }}` template against a feature's properties (values escaped). */
const renderTemplate = (template, properties) =>
  template.replace(/{{\s*([^{}]+?)\s*}}/g, (_, key) => escapeHtml(properties?.[key]));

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
  container.style.height = model.get("height");
  el.appendChild(container);

  let map = null;
  let draw = null;
  let synced = false;
  let readyTimer = null;
  const controlsAdded = new Set();
  const tooltips = new Map(); // layer id -> template
  const popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false });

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

  const setTooltip = (layerId, template) => {
    const known = tooltips.has(layerId);
    tooltips.set(layerId, template);
    if (known) return; // handlers already read the current template
    map.on("mousemove", layerId, (e) => {
      const feature = e.features?.[0];
      if (feature === undefined) return;
      map.getCanvas().style.cursor = "pointer";
      popup
        .setLngLat(e.lngLat)
        .setHTML(renderTemplate(tooltips.get(layerId), feature.properties))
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
    setProjection: (type) => map.setProjection({ type }),
    addSource: (id, spec) => upsertSource(id, spec),
    addLayer: (layer, beforeId) => upsertLayer(layer, beforeId),
    setData: (id, data) => map.getSource(id)?.setData(data),
    setTiles: (id, tiles) => map.getSource(id)?.setTiles(viewTiles(tiles)),
    setPaintProperty: (id, prop, value) => map.setPaintProperty(id, prop, value),
    setLayoutProperty: (id, prop, value) => map.setLayoutProperty(id, prop, value),
    setFilter: (id, filter) => map.setFilter(id, filter ?? null),
    setTooltip: (id, template) => setTooltip(id, template),
    addControl: (control) => addControl(control),
    addDraw: (spec) => addDraw(spec),
  };

  const applyOp = (op, args) => {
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

  const createMap = () => {
    const options = { ...model.get("map_options"), container };
    map = new maplibregl.Map(options);
    wireInteractions();
    map.on("error", (e) => console.error("[mapso] maplibre error", e.error?.message ?? e));
    map.on("webglcontextrestored", reloadAfterContextLoss);
    map.once("load", () => {
      log("map loaded");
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
    container.style.height = model.get("height");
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
    popup.remove();
    map?.remove();
    map = null;
  };
}

export default { render };
