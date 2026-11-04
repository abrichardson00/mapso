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

  // ---- python -> map --------------------------------------------------------------

  const upsertSource = (id, spec) => {
    const existing = map.getSource(id);
    if (existing === undefined) map.addSource(id, spec);
    else if (spec.type === "geojson" && existing.setData) existing.setData(spec.data);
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

  const onMessage = (msg) => {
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

  const createMap = () => {
    const options = { ...model.get("map_options"), container };
    map = new maplibregl.Map(options);
    wireInteractions();
    map.on("error", (e) => console.error("[mapso] maplibre error", e.error?.message ?? e));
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
