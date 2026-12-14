// mapso control widgets (an anywidget ESM module): a brushable histogram for a range
// filter, a clickable category list for a multi-select filter, a synced select, and the
// layer control (restyle the map's layers).
//
// The same rule as the map widget (index.js): PYTHON OWNS THE VALUE. A view that brushes
// or clicks writes the new value to its model; the kernel applies it (to the map filter)
// and sends it back out to EVERY view as a state update - marimo does not relay one
// browser's write to the other views by itself. So every view, including the one that
// made the change, hears about every change the same way, through `change:<trait>`.
// Each view ignores an update equal to what it already shows (the echo of its own write),
// which is what stops the round trip from looping. A view that mounts later gets the
// current value with the model's state, because the value is a trait, not a message.
//
// Nothing here assumes `location.origin` (marimo-studio serves views in a sandboxed
// iframe) and there are no dependencies: the histogram is hand-drawn SVG.

const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
const sameSet = (a, b) => same([...(a ?? [])].sort(), [...(b ?? [])].sort());
const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));

const el = (tag, className, parent) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  parent?.appendChild(node);
  return node;
};
const SVG_NS = "http://www.w3.org/2000/svg";
const svg = (tag, attrs = {}, parent) => {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  parent?.appendChild(node);
  return node;
};

const pad2 = (n) => String(n).padStart(2, "0");
const DAY_MS = 864e5;

/** A timestamp (epoch ms, shown as UTC - the data is naive) at a precision that fits `span`. */
const fmtTime = (ms, spanMs) => {
  const d = new Date(ms);
  if (Number.isNaN(d.getTime())) return "";
  const ymd = `${d.getUTCFullYear()}-${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}`;
  if (spanMs > 4 * 365 * DAY_MS) return String(d.getUTCFullYear());
  if (spanMs > 3 * DAY_MS) return ymd;
  const hm = `${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}`;
  if (spanMs > 2 * 3600e3) return `${ymd} ${hm}`;
  return `${ymd} ${hm}:${pad2(d.getUTCSeconds())}`;
};

const fmtNumber = (v) => {
  if (!Number.isFinite(v)) return "";
  const a = Math.abs(v);
  if (a !== 0 && (a >= 1e9 || a < 1e-4)) return v.toExponential(2);
  return String(Number(v.toPrecision(5)));
};

/** A count: crossfilter counts can be fractional (time-bucket weights), so round. */
const fmtCount = (v) => (Number.isFinite(v) ? Math.round(v).toLocaleString("en-GB") : "");

const formatter = (kind) => (v, span) => (kind === "time" ? fmtTime(v, span) : fmtNumber(v));

// ---- axis ticks ----
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const HOUR_MS = 36e5;
// steps that land on round UTC times; past a week, calendar months and years
const TIME_STEPS = [1e3, 5e3, 15e3, 30e3, 6e4, 3e5, 9e5, 18e5, HOUR_MS, 3 * HOUR_MS,
                    6 * HOUR_MS, 12 * HOUR_MS, DAY_MS, 2 * DAY_MS, 7 * DAY_MS];
const MONTH_STEPS = [1, 3, 6, 12, 24, 60, 120, 240, 600, 1200];

/** A tick's label: a day as "1 Jun", a time of day as "06:00", a month as "Jun 2023". */
const timeTickLabel = (t, step) => {
  const d = new Date(t);
  if (step >= 12 * 30 * DAY_MS) return String(d.getUTCFullYear());
  if (step >= 28 * DAY_MS) return `${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
  const day = `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`;
  if (step >= DAY_MS || t % DAY_MS === 0) return day;
  const hm = `${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}`;
  return step < 6e4 ? `${hm}:${pad2(d.getUTCSeconds())}` : hm;
};

/** Ticks [{v, label}] across [lo, hi], at most `max` of them, on round values. */
const axisTicks = (kind, lo, hi, max) => {
  const span = hi - lo;
  if (max < 1 || !(span > 0)) return [];
  const out = [];
  if (kind === "time") {
    const step = TIME_STEPS.find((st) => span / st <= max);
    if (step) {
      for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) out.push({ v: t, label: timeTickLabel(t, step) });
      return out;
    }
    const months = MONTH_STEPS.find((m) => span / (m * 30.44 * DAY_MS) <= max) ?? 1200;
    const d = new Date(lo);
    let index = d.getUTCFullYear() * 12 + d.getUTCMonth();
    if (Date.UTC(Math.floor(index / 12), index % 12, 1) < lo) index += 1;
    index = Math.ceil(index / months) * months;
    for (;; index += months) {
      const t = Date.UTC(Math.floor(index / 12), index % 12, 1);
      if (t > hi) break;
      out.push({ v: t, label: timeTickLabel(t, months * 30 * DAY_MS) });
    }
    return out;
  }
  const raw = span / max;
  const pow = 10 ** Math.floor(Math.log10(raw));
  const m = raw / pow;
  const step = (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * pow;
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) {
    const value = Number(v.toPrecision(12));
    out.push({ v: value, label: fmtNumber(value) });
  }
  return out;
};

/** The label / value / buttons strip above a control. */
const head = (parent, label) => {
  const strip = el("div", "mapso-control-head", parent);
  const labelEl = el("span", "mapso-control-label", strip);
  labelEl.textContent = label ?? "";
  const valueEl = el("span", "mapso-control-value", strip);
  return { strip, labelEl, valueEl };
};

// ---- range: a histogram with an x brush ---------------------------------------------

const EDGE_PX = 6; // grab zone at each brush edge
const MIN_BRUSH_PX = 2; // narrower than this on release = no brush

function renderRange({ model, el: root }) {
  const container = el("div", "mapso-control mapso-range", root);
  const { labelEl, valueEl, strip } = head(container, model.get("label"));
  const clearBtn = el("button", "mapso-control-btn", strip);
  clearBtn.type = "button";
  clearBtn.textContent = "clear";
  clearBtn.title = "Clear the selection";
  const plot = svg("svg", { class: "mapso-range-plot" }, container);
  const barsG = svg("g", { class: "bars" }, plot);
  const brushG = svg("g", { class: "brush" }, plot);
  const overlay = svg("rect", { class: "overlay" }, plot);
  svg("title", {}, overlay).textContent = "Click and drag to filter";
  const axisG = svg("g", { class: "axis" }, plot);

  const fmt = () => formatter(model.get("kind"));
  // what this view currently shows; compared with incoming updates to drop echoes
  let shown = model.get("selection") ?? null;
  let live = null; // the brush while dragging (data units), null when not dragging
  let drag = null;

  const geometry = () => {
    const width = Math.max(container.clientWidth, 40);
    // a host can size the plot in its own CSS (--mapso-range-height, in px), as it sizes
    // the map with --mapso-map-height; unset, the control's `height` trait
    const cssHeight = parseFloat(getComputedStyle(container).getPropertyValue("--mapso-range-height"));
    const height = Math.max(cssHeight || Number(model.get("height")) || 64, 32);
    const axisH = 14;
    return { width, height, plotH: height - axisH, left: 1, right: width - 1 };
  };
  const domain = () => {
    const d = model.get("domain") ?? [0, 1];
    const lo = Number(d[0]);
    const hi = Number(d[1]);
    return hi > lo ? [lo, hi] : [lo, lo + 1];
  };
  const scale = (g) => {
    const [lo, hi] = domain();
    const k = (g.right - g.left) / (hi - lo);
    return {
      x: (v) => g.left + (v - lo) * k,
      v: (px) => lo + (px - g.left) / k,
    };
  };

  // no brush: nothing in the header; a hint sits in the axis row instead (drawHint)
  const HINT = "click and drag to filter";
  const selectionText = (sel) => {
    const f = fmt();
    if (sel === null) return "";
    const a = f(sel[0], sel[1] - sel[0]);
    let b = f(sel[1], sel[1] - sel[0]);
    // the same day at both ends: print the date once ("2023-06-01 06:09 – 09:09")
    const [da, ta] = a.split(" ");
    const [db, tb] = b.split(" ");
    if (model.get("kind") === "time" && ta && tb && da === db) b = tb;
    return `${a} – ${b}`;
  };

  const drawBars = (g, s) => {
    barsG.replaceChildren();
    const bins = model.get("bins") ?? {};
    const xs = bins.x ?? [];
    const counts = bins.count ?? [];
    const width = Number(bins.width) || (domain()[1] - domain()[0]) / Math.max(xs.length, 1);
    // crossfilter counts are keyed by bin INDEX, not by x: Python computes the current
    // bins' x from the bin number, which can differ from the scanned histogram's x by
    // float rounding, and an exact-x lookup would then draw nothing
    const [lo] = domain();
    const binOf = (x) => Math.round((Number(x) - lo) / width);
    const current = model.get("current");
    const curByBin = new Map();
    if (current?.x) current.x.forEach((x, i) => curByBin.set(binOf(x), Number(current.count[i])));
    const max = Math.max(1, ...counts.map(Number));
    const sel = live ?? shown;
    xs.forEach((x0, i) => {
      const x = Number(x0);
      const px = s.x(x);
      const w = Math.max(1, s.x(x + width) - px - 0.5);
      const h = (Number(counts[i]) / max) * g.plotH;
      // a per-value bar (one value, drawn `width` wide) is in the brush when its VALUE is,
      // as the filter decides; a bin spans its width, so touching the brush is enough
      const out = sel !== null && (bins.per_value ? x < sel[0] || x > sel[1]
                                                  : x + width < sel[0] || x > sel[1]);
      // with no counts for the current state to draw over them (synced_range, or
      // crossfilter off), the bars ARE the data: drawn in the accent, not grey
      svg("rect", {
        class: `bar base${curByBin.size ? "" : " solo"}${out ? " out" : ""}`,
        x: px, y: g.plotH - h, width: w, height: h,
      }, barsG);
      if (curByBin.size) {
        const c = curByBin.get(binOf(x)) ?? 0;
        const hc = Math.min(g.plotH, (c / max) * g.plotH);
        svg("rect", {
          class: `bar cur${out ? " out" : ""}`,
          x: px, y: g.plotH - hc, width: w, height: hc,
        }, barsG);
      }
    });
  };

  const drawBrush = (g, s) => {
    brushG.replaceChildren();
    const sel = live ?? shown;
    valueEl.textContent = selectionText(sel);
    valueEl.title = valueEl.textContent; // the whole text, when the strip truncates it
    container.classList.toggle("has-selection", sel !== null);
    drawHint(g, sel === null);
    if (sel === null) return;
    const x0 = s.x(sel[0]);
    const x1 = s.x(sel[1]);
    svg("rect", { class: "body", x: x0, y: 0, width: Math.max(1, x1 - x0), height: g.plotH }, brushG);
    svg("line", { class: "edge", x1: x0, x2: x0, y1: 0, y2: g.plotH }, brushG);
    svg("line", { class: "edge", x1: x1, x2: x1, y1: 0, y2: g.plotH }, brushG);
  };

  // the hint goes between the axis's end labels, so it never competes with the label for
  // the header's width; dropped where the control is too narrow to fit it between them
  let hintEl = null;
  const drawHint = (g, show) => {
    hintEl?.remove();
    hintEl = null;
    if (!show) return;
    hintEl = svg("text", { class: "hint", x: (g.left + g.right) / 2, y: g.height - 3,
                           "text-anchor": "middle" }, plot);
    hintEl.textContent = HINT;
    const ends = [...axisG.querySelectorAll("text.end")].map((t) => t.getComputedTextLength());
    const room = g.right - g.left - 2 * Math.max(0, ...ends) - 16;
    const w = hintEl.getComputedTextLength();
    if (w > room) {
      hintEl.remove();
      hintEl = null;
      return;
    }
    // tick labels give way to the hint
    const cx = (g.left + g.right) / 2;
    for (const tick of axisG.querySelectorAll("g.tick")) {
      const x = Number(tick.dataset.x);
      const half = Number(tick.dataset.w) / 2;
      if (x + half > cx - w / 2 - 8 && x - half < cx + w / 2 + 8) tick.remove();
    }
  };

  const drawAxis = (g, s) => {
    axisG.replaceChildren();
    const [lo, hi] = domain();
    const f = fmt();
    const y = g.height - 3;
    const left = svg("text", { class: "end", x: g.left, y, "text-anchor": "start" }, axisG);
    left.textContent = f(lo, hi - lo);
    const right = svg("text", { class: "end", x: g.right, y, "text-anchor": "end" }, axisG);
    right.textContent = f(hi, hi - lo);
    // round values between the ends, wherever their labels fit
    const GAP = 10;
    let free = g.left + left.getComputedTextLength() + GAP; // left edge still free
    const stop = g.right - right.getComputedTextLength() - GAP;
    const max = Math.floor((g.right - g.left) / 60); // labels that collide are dropped
    for (const { v, label } of axisTicks(model.get("kind"), lo, hi, max)) {
      const x = s.x(v);
      const tick = svg("g", { class: "tick" }, axisG);
      const text = svg("text", { x, y, "text-anchor": "middle" }, tick);
      text.textContent = label;
      const w = text.getComputedTextLength();
      if (x - w / 2 < free || x + w / 2 > stop) {
        tick.remove();
        continue;
      }
      svg("line", { x1: x, x2: x, y1: g.plotH, y2: g.plotH + 3 }, tick);
      tick.dataset.x = String(x);
      tick.dataset.w = String(w);
      free = x + w / 2 + GAP;
    }
  };

  const draw = () => {
    const g = geometry();
    const s = scale(g);
    plot.setAttribute("width", g.width);
    plot.setAttribute("height", g.height);
    plot.setAttribute("viewBox", `0 0 ${g.width} ${g.height}`);
    overlay.setAttribute("x", 0);
    overlay.setAttribute("y", 0);
    overlay.setAttribute("width", g.width);
    overlay.setAttribute("height", g.plotH);
    labelEl.textContent = model.get("label") ?? "";
    drawBars(g, s);
    drawAxis(g, s); // before the brush: the hint is placed between the axis labels
    drawBrush(g, s);
  };

  // ---- brushing ----
  const commit = (sel) => {
    live = null;
    if (same(sel, shown)) return draw();
    shown = sel;
    draw();
    model.set("selection", sel);
    model.save_changes();
  };

  const hit = (px) => {
    const sel = shown;
    if (sel === null) return "new";
    const s = scale(geometry());
    const x0 = s.x(sel[0]);
    const x1 = s.x(sel[1]);
    if (Math.abs(px - x0) <= EDGE_PX) return "left";
    if (Math.abs(px - x1) <= EDGE_PX) return "right";
    if (px > x0 && px < x1) return "move";
    return "new";
  };
  const localX = (e) => e.clientX - plot.getBoundingClientRect().left;

  overlay.addEventListener("pointermove", (e) => {
    if (drag !== null) return;
    const mode = hit(localX(e));
    overlay.style.cursor = mode === "move" ? "move" : mode === "new" ? "crosshair" : "ew-resize";
  });
  overlay.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    overlay.setPointerCapture(e.pointerId);
    const px = localX(e);
    const g = geometry();
    const s = scale(g);
    const mode = hit(px);
    drag = { mode, startPx: px, start: shown, g, s, moved: false };
    if (mode === "new") live = null;
  });
  overlay.addEventListener("pointermove", (e) => {
    if (drag === null) return;
    const { mode, startPx, start, g, s } = drag;
    const [lo, hi] = domain();
    const px = clamp(localX(e), g.left, g.right);
    if (Math.abs(px - startPx) >= 1) drag.moved = true;
    // with a `snap` step the edges land on multiples of it from the domain's start: a new
    // brush widens out to whole steps (a short drag picks the step under it), a dragged
    // edge or a moved brush goes to the nearest one
    const step = Number(model.get("snap")) || 0;
    const snap = (v, how) => (step > 0 ? clamp(lo + how((v - lo) / step) * step, lo, hi) : v);
    if (mode === "new") {
      const a = snap(s.v(Math.min(px, startPx)), Math.floor);
      const b = snap(s.v(Math.max(px, startPx)), Math.ceil);
      live = [a, b];
    } else if (mode === "move") {
      const w = start[1] - start[0];
      let a = snap(s.v(s.x(start[0]) + (px - startPx)), Math.round);
      a = clamp(a, lo, hi - w);
      live = [a, a + w];
    } else if (mode === "left") {
      const v = snap(s.v(px), Math.round);
      live = v <= start[1] ? [v, start[1]] : [start[1], v];
    } else {
      const v = snap(s.v(px), Math.round);
      live = v >= start[0] ? [start[0], v] : [v, start[0]];
    }
    const sel = live;
    live = sel;
    drawBars(g, s);
    drawBrush(g, s);
  });
  const endDrag = (e) => {
    if (drag === null) return;
    const { mode, moved, s } = drag;
    drag = null;
    const sel = live;
    live = null;
    if (!moved) {
      // a click outside the brush clears it; a click on it leaves it alone
      if (mode === "new" && shown !== null) commit(null);
      else draw();
      return;
    }
    if (sel === null) return draw();
    const [lo, hi] = domain();
    const a = clamp(sel[0], lo, hi);
    const b = clamp(sel[1], lo, hi);
    if (s.x(b) - s.x(a) < MIN_BRUSH_PX) return commit(null);
    // snapped to the domain edges, so a brush over everything is exactly "no filter"
    commit([a, b]);
    void e;
  };
  overlay.addEventListener("pointerup", endDrag);
  overlay.addEventListener("pointercancel", endDrag);
  overlay.addEventListener("dblclick", () => commit(null));
  clearBtn.addEventListener("click", () => commit(null));

  // ---- python -> view ----
  const onSelection = () => {
    const incoming = model.get("selection") ?? null;
    if (same(incoming, shown)) return; // the echo of our own write, or a repeat
    shown = incoming;
    live = null;
    drag = null;
    draw();
  };
  model.on("change:selection", onSelection);
  const redraws = ["change:bins", "change:current", "change:domain", "change:label", "change:kind", "change:height"];
  for (const ev of redraws) model.on(ev, draw);

  const observer = new ResizeObserver(() => draw());
  observer.observe(container);
  draw();

  return () => {
    observer.disconnect();
    model.off("change:selection", onSelection);
    for (const ev of redraws) model.off(ev, draw);
  };
}

// ---- category: a clickable list of values with count bars ----------------------------

function renderCategory({ model, el: root }) {
  const container = el("div", "mapso-control mapso-category", root);
  const { labelEl, valueEl, strip } = head(container, model.get("label"));
  const allBtn = el("button", "mapso-control-btn", strip);
  allBtn.type = "button";
  allBtn.textContent = "all";
  const noneBtn = el("button", "mapso-control-btn", strip);
  noneBtn.type = "button";
  noneBtn.textContent = "none";
  const rows = el("div", "mapso-category-rows", container);

  let shown = [...(model.get("selected") ?? [])];

  const draw = () => {
    rows.replaceChildren();
    labelEl.textContent = model.get("label") ?? "";
    const options = model.get("options") ?? [];
    const current = model.get("current");
    const selected = new Set(shown.map((v) => JSON.stringify(v)));
    const max = Math.max(1, ...options.map((o) => Number(o.count) || 0));
    valueEl.textContent = `${selected.size} of ${options.length}`;
    for (const option of options) {
      const key = JSON.stringify(option.value);
      const on = selected.has(key);
      const row = el("div", `mapso-category-row${on ? " on" : ""}`, rows);
      el("span", "box", row);
      const name = el("span", "name", row);
      name.textContent = String(option.value);
      name.title = String(option.value);
      const bar = el("span", "bar", row);
      const base = el("i", "base", bar);
      base.style.width = `${((Number(option.count) || 0) / max) * 100}%`;
      let shownCount = option.count;
      if (current !== null && current !== undefined) {
        const c = Number(current[String(option.value)] ?? 0);
        const cur = el("i", "cur", bar);
        cur.style.width = `${Math.min(100, (c / max) * 100)}%`;
        shownCount = c;
      }
      const n = el("span", "n", row);
      n.textContent = shownCount === null || shownCount === undefined ? "" : fmtCount(Number(shownCount));
      row.addEventListener("click", (e) => {
        // click toggles one value; alt/meta-click keeps only that value
        const only = e.altKey || e.metaKey;
        const next = only
          ? [option.value]
          : on ? shown.filter((v) => JSON.stringify(v) !== key) : [...shown, option.value];
        commit(next);
      });
    }
  };

  const commit = (next) => {
    if (sameSet(next, shown)) return;
    shown = [...next];
    draw();
    model.set("selected", shown);
    model.save_changes();
  };
  allBtn.addEventListener("click", () => commit((model.get("options") ?? []).map((o) => o.value)));
  noneBtn.addEventListener("click", () => commit([]));

  const onSelected = () => {
    const incoming = model.get("selected") ?? [];
    if (sameSet(incoming, shown)) return; // our own echo
    shown = [...incoming];
    draw();
  };
  model.on("change:selected", onSelected);
  const redraws = ["change:options", "change:current", "change:label"];
  for (const ev of redraws) model.on(ev, draw);
  draw();
  return () => {
    model.off("change:selected", onSelected);
    for (const ev of redraws) model.off(ev, draw);
  };
}

// ---- select: one value out of a list -------------------------------------------------

function renderSelect({ model, el: root }) {
  const container = el("div", "mapso-control mapso-select", root);
  const label = el("label", "", container);
  const labelEl = el("span", "mapso-control-label", label);
  const select = el("select", "", label);

  let shown = model.get("value") ?? null;
  const keyOf = (v) => JSON.stringify(v ?? null);

  const draw = () => {
    labelEl.textContent = model.get("label") ?? "";
    select.replaceChildren();
    const options = model.get("options") ?? [];
    options.forEach((option, i) => {
      const o = el("option", "", select);
      o.value = String(i);
      o.textContent = String(option.label ?? option.value);
    });
    const index = options.findIndex((o) => keyOf(o.value) === keyOf(shown));
    select.selectedIndex = index;
  };

  select.addEventListener("change", () => {
    const options = model.get("options") ?? [];
    const option = options[Number(select.value)];
    if (option === undefined || keyOf(option.value) === keyOf(shown)) return;
    shown = option.value;
    model.set("value", shown);
    model.save_changes();
  });

  const onValue = () => {
    const incoming = model.get("value") ?? null;
    if (keyOf(incoming) === keyOf(shown)) return; // our own echo
    shown = incoming;
    draw();
  };
  model.on("change:value", onValue);
  const redraws = ["change:options", "change:label"];
  for (const ev of redraws) model.on(ev, draw);
  draw();
  return () => {
    model.off("change:value", onValue);
    for (const ev of redraws) model.off(ev, draw);
  };
}

// ---- layers: restyle the map's layers ----------------------------------------------
//
// Python owns the style (Map.update_layer): a view sends {"type": "edit", layer, changes}
// and the map answers by setting `layers`, which reaches every view. A slider sends while
// it is dragged (throttled), so the map restyles live. An input the user is working
// (a slider under the pointer, an open colour picker) is not overwritten by the updates
// its own edits cause; everything else follows `layers`. The DOM is rebuilt only when the
// shape changes (layers, options); values are updated in place, so an open colour picker
// or a focused select survives every update.

const SEND_EVERY_MS = 60;

const decimals = (step) => {
  const s = String(step);
  return s.includes(".") ? s.length - s.indexOf(".") - 1 : 0;
};

/** A CSS gradient through a colormap's sampled colours. */
const rampCss = (colors) =>
  colors?.length ? `linear-gradient(90deg, ${colors.join(", ")})` : "transparent";

/** `fn`, called at most every `ms` while it keeps being called; flush() sends the last. */
const throttle = (fn, ms) => {
  let last = 0;
  let timer = null;
  let pending = null;
  const run = () => {
    timer = null;
    last = Date.now();
    const args = pending;
    pending = null;
    if (args) fn(...args);
  };
  const call = (...args) => {
    pending = args;
    const wait = ms - (Date.now() - last);
    if (wait <= 0) run();
    else if (timer === null) timer = setTimeout(run, wait);
  };
  call.flush = (...args) => {
    clearTimeout(timer);
    timer = null;
    pending = args.length ? args : pending;
    run();
  };
  return call;
};

// ---- colour helpers (the layer control's colour popover) -----------------------------

/** Any CSS colour as #rrggbb (what <input type="color"> takes), or null. */
const toHex = (() => {
  let ctx = null;
  return (css) => {
    if (!css) return null;
    ctx ??= document.createElement("canvas").getContext("2d");
    if (!ctx) return null;
    ctx.fillStyle = "#010203";
    ctx.fillStyle = css;
    const v = ctx.fillStyle;
    if (v === "#010203" && css.trim().toLowerCase() !== "#010203") return null; // not a colour
    if (v.startsWith("#")) return v.slice(0, 7);
    const m = v.match(/rgba?\(([^)]+)\)/);
    if (!m) return null;
    const [r, g, b, a] = m[1].split(",").map((x) => parseFloat(x));
    if (a === 0) return null; // transparent: nothing to offer
    return `#${[r, g, b].map((x) => Math.round(x).toString(16).padStart(2, "0")).join("")}`;
  };
})();

/** A CSS list of colours, split on spaces/commas outside parentheses. */
const splitColors = (text) => {
  const out = [];
  let depth = 0;
  let cur = "";
  for (const ch of text ?? "") {
    if (ch === "(") depth++;
    if (ch === ")") depth--;
    if (depth === 0 && (ch === "," || /\s/.test(ch))) {
      if (cur.trim()) out.push(cur.trim());
      cur = "";
    } else cur += ch;
  }
  if (cur.trim()) out.push(cur.trim());
  return out;
};

// offered after the host's own colours: mid-lightness hues that read on light and dark
// basemaps (the same rule as map/config.py's COLORMAPS)
const DEFAULT_SWATCHES = [
  "#00796b", "#2f7ed8", "#7b61c9", "#c2185b", "#d84315", "#f5a623", "#7cb342", "#607d8b",
];

/**
 * The colours a colour picker offers: the HOST's first - its accent (the control's
 * --mapso-accent: --mapso-control-accent, marimo's --primary, JupyterLab's brand colour)
 * and any it lists in --mapso-control-swatches - then DEFAULT_SWATCHES. Read when the
 * picker opens, so they follow a theme change.
 */
const themeSwatches = (node) => {
  const style = getComputedStyle(node);
  const host = [
    style.getPropertyValue("--mapso-accent"),
    ...splitColors(style.getPropertyValue("--mapso-control-swatches")),
  ].map(toHex).filter(Boolean);
  return [...new Set([...host, ...DEFAULT_SWATCHES])].slice(0, 12);
};

const POPOVER = typeof HTMLElement !== "undefined" && "showPopover" in HTMLElement.prototype;

const optionList = (select, options, noneLabel) => {
  select.replaceChildren();
  if (noneLabel !== undefined) {
    const none = el("option", "", select);
    none.value = "";
    none.textContent = noneLabel;
  }
  for (const option of options ?? []) {
    const o = el("option", "", select);
    o.value = option.value;
    o.textContent = option.label ?? option.value;
  }
};

function renderLayers({ model, el: root }) {
  const container = el("div", "mapso-control mapso-layers", root);
  const labelStrip = el("div", "mapso-control-head", container);
  const labelEl = el("span", "mapso-control-label", labelStrip);
  // layout "dropdown": a picker of layers above ONE layer's card (which layer is picked is
  // this view's own business, like an open accordion); "list": every card, stacked
  const picker = el("select", "mapso-layer-select mapso-layer-picker", container);
  picker.title = "Layer to edit";
  const list = el("div", "mapso-layers-list", container);
  let picked = null; // the picked layer's id
  let cards = [];

  const busy = new Set(); // inputs the user is working right now
  const isBusy = (input) => busy.has(input);
  const holdWhile = (input, start, end) => {
    input.addEventListener(start, () => busy.add(input));
    for (const ev of [].concat(end)) input.addEventListener(ev, () => busy.delete(input));
  };

  const send = (layer, changes) => model.send({ type: "edit", layer, changes });
  const closers = []; // close each layer's open popover before the DOM is rebuilt

  let shapeKey = null;
  let updaters = [];

  // the parts of the state that decide which inputs exist; values are left out
  const shapeOf = (layers, colormaps) => JSON.stringify([
    colormaps.map((c) => c.name),
    layers.map((l) => [l.id, l.label, l.type, l.type_options ?? null, l.color.ramp_only,
                       l.color.by_options, l.text_options ?? null, l.opacity_by_options ?? null,
                       l.sizes.map((s) => [s.arg, s.label, s.min, s.max, s.step, s.by_options ?? null])]),
  ]);

  /** A labelled row: label | content. */
  const row = (parent, label) => {
    const r = el("div", "mapso-layer-row", parent);
    const l = el("span", "mapso-layer-row-label", r);
    l.textContent = label;
    return el("div", "mapso-layer-row-body", r);
  };

  /** A slider with its value; returns an updater. `onValue(v, final)`. */
  const slider = (parent, spec, onValue) => {
    const wrap = el("div", "mapso-slider", parent);
    const input = el("input", "", wrap);
    input.type = "range";
    input.min = spec.min;
    input.max = spec.max;
    input.step = spec.step;
    const out = el("output", "", wrap);
    const show = (v) => { out.textContent = Number(v).toFixed(decimals(spec.step)); };
    const sendLive = throttle((v) => onValue(v), SEND_EVERY_MS);
    // a click without a drag fires no "change": pointerup ends the hold too
    holdWhile(input, "pointerdown", ["change", "pointerup", "pointercancel", "blur"]);
    input.addEventListener("input", () => {
      show(input.value);
      sendLive(Number(input.value));
    });
    input.addEventListener("change", () => sendLive.flush(Number(input.value)));
    return (value, max) => {
      if (max !== undefined) input.max = max;
      if (isBusy(input)) return;
      if (Number(input.value) !== Number(value)) input.value = value;
      show(value);
    };
  };

  /** A column <select> with a "none" entry; returns an updater. */
  const columnSelect = (parent, options, noneLabel, onPick) => {
    const select = el("select", "mapso-layer-select", parent);
    optionList(select, options, noneLabel);
    select.addEventListener("change", () => onPick(select.value === "" ? null : select.value));
    return (value) => {
      const v = value ?? "";
      if (select.value !== v) select.value = v;
    };
  };

  const buildLayer = (layer, colormaps) => {
    const id = layer.id;
    const card = el("section", "mapso-layer", list);
    card.dataset.layer = id;
    cards.push(card);
    const headRow = el("div", "mapso-layer-head", card);
    const title = el("label", "mapso-layer-title", headRow);
    const toggle = el("input", "", title);
    toggle.type = "checkbox";
    toggle.title = "Show or hide this layer";
    toggle.addEventListener("change", () => send(id, { visible: toggle.checked }));
    const swatch = el("span", "mapso-layer-swatch", title);
    const name = el("span", "mapso-layer-name", title);
    name.textContent = layer.label;
    name.title = layer.id;
    // the layer's type (circles, heatmap, ...): the map swaps the MapLibre layer in place
    let setType = null;
    if ((layer.type_options ?? []).length > 1) {
      const typeSelect = el("select", "mapso-layer-select mapso-layer-type", headRow);
      typeSelect.title = "Draw this layer as";
      optionList(typeSelect, layer.type_options);
      typeSelect.addEventListener("change", () => send(id, { type: typeSelect.value }));
      setType = (v) => {
        if (typeSelect.value !== v) typeSelect.value = v;
      };
    }
    const body = el("div", "mapso-layer-body", card);
    const ups = [];

    // colour: a compact trigger (swatch + what it shows) that opens a popover with the
    // choices - one colour, a blend of two, or a palette - so the card keeps its size
    const colorBody = row(body, "Colour");
    const trigger = el("button", "mapso-color-trigger", colorBody);
    trigger.type = "button";
    trigger.title = "Change the colours";
    const trigSwatch = el("span", "mapso-color-trigger-swatch", trigger);
    const trigText = el("span", "mapso-color-trigger-text", trigger);
    el("span", "mapso-color-trigger-caret", trigger);

    // the popover sits in the top layer (popover="manual"), so no scrolling or
    // overflow-hidden ancestor clips it and nothing around it moves
    const pop = el("div", "mapso-color-pop", container);
    if (POPOVER) pop.popover = "manual";
    pop.hidden = !POPOVER;
    let open = false;
    const place = () => {
      const r = trigger.getBoundingClientRect();
      const width = Math.max(r.width, 236);
      const left = clamp(r.right - width, 8, Math.max(8, innerWidth - width - 8));
      pop.style.width = `${width}px`;
      pop.style.left = `${left}px`;
      const h = pop.offsetHeight;
      const below = r.bottom + 4;
      pop.style.top = `${below + h > innerHeight - 8 && r.top - h - 4 > 8 ? r.top - h - 4 : below}px`;
    };
    const outside = (e) => {
      const path = e.composedPath();
      if (!path.includes(pop) && !path.includes(trigger)) setOpen(false);
    };
    const onKey = (e) => { if (e.key === "Escape") setOpen(false); };
    const setOpen = (want) => {
      if (want === open) return;
      open = want;
      trigger.classList.toggle("open", open);
      if (open) {
        renderSwatches();
        if (POPOVER) pop.showPopover(); else pop.hidden = false;
        place();
        document.addEventListener("pointerdown", outside, true);
        document.addEventListener("keydown", onKey, true);
        addEventListener("scroll", place, true);
        addEventListener("resize", place);
      } else {
        if (POPOVER) { if (pop.matches(":popover-open")) pop.hidePopover(); } else pop.hidden = true;
        document.removeEventListener("pointerdown", outside, true);
        document.removeEventListener("keydown", onKey, true);
        removeEventListener("scroll", place, true);
        removeEventListener("resize", place);
      }
    };
    trigger.addEventListener("click", () => setOpen(!open));
    closers.push(() => setOpen(false));

    // the kinds of colouring: a heatmap is always a ramp over density
    const modes = layer.color.ramp_only
      ? [["blend", "Blend"], ["palette", "Palette"]]
      : [["single", "Single"], ["blend", "Blend"], ["palette", "Palette"]];
    const seg = el("div", "mapso-seg", pop);
    const segButtons = new Map();
    let current = null; // the layer's colour state, as last drawn
    const byOf = () => current?.color.by ?? current?.color.last_by ?? null;
    const graded = (changes) => (layer.color.ramp_only ? changes : { color_by: byOf(), ...changes });
    for (const [mode, label] of modes) {
      const b = el("button", "", seg);
      b.type = "button";
      b.textContent = label;
      b.addEventListener("click", () => {
        if (!current) return;
        if (mode === "single") send(id, { color_by: null });
        else if (mode === "blend") send(id, graded({ colormap: current.color.blend }));
        else send(id, graded({ colormap: current.color.palette }));
      });
      segButtons.set(mode, b);
    }

    // the column a ramp grades by (a heatmap grades by density)
    let setBy = null;
    let byRow = null;
    if (!layer.color.ramp_only) {
      byRow = el("div", "mapso-pop-row", pop);
      el("span", "mapso-pop-label", byRow).textContent = "by";
      setBy = columnSelect(byRow, layer.color.by_options, undefined,
                           (v) => send(id, { color_by: v }));
    }

    /** A colour input + the swatches; `pick(hex, final)`. Returns {input, swatches, set}. */
    const colorChooser = (parent, label, pick) => {
      const wrap = el("div", "mapso-pop-row mapso-chooser", parent);
      el("span", "mapso-pop-label", wrap).textContent = label;
      const right = el("div", "mapso-chooser-body", wrap);
      const swatches = el("div", "mapso-swatches", right);
      const custom = el("label", "mapso-swatch-custom", right);
      custom.title = "Any colour";
      const input = el("input", "", custom);
      input.type = "color";
      const text = el("span", "", custom);
      const sendLive = throttle((v) => pick(v), SEND_EVERY_MS * 2);
      holdWhile(input, "focus", ["change", "blur"]);
      input.addEventListener("input", () => { text.textContent = input.value; sendLive(input.value); });
      input.addEventListener("change", () => sendLive.flush(input.value));
      const set = (hex) => {
        if (!isBusy(input) && input.value !== hex) input.value = hex;
        if (!isBusy(input)) text.textContent = hex;
        for (const b of swatches.children) b.classList.toggle("on", b.dataset.color === hex);
      };
      return { swatches, set, pick };
    };

    // single colour
    const singlePanel = el("div", "mapso-pop-panel", pop);
    const single = layer.color.ramp_only ? null
      : colorChooser(singlePanel, "colour", (v) => send(id, { color: v }));

    // blend: a ramp between two colours of your own
    const blendPanel = el("div", "mapso-pop-panel", pop);
    const blendRow = el("div", "mapso-pop-row", blendPanel);
    el("span", "mapso-pop-label", blendRow).textContent = "";
    const blendPreview = el("div", "mapso-blend-preview", blendRow);
    const swap = el("button", "mapso-control-btn mapso-blend-swap", blendRow);
    swap.type = "button";
    swap.textContent = "⇄";
    swap.title = "Swap the two ends";
    swap.addEventListener("click", () => {
      if (current) send(id, graded({ colormap: [...current.color.blend].reverse() }));
    });
    const blendEnd = (i) => (v) => {
      if (!current) return;
      const next = [...current.color.blend];
      next[i] = v;
      blendPreview.style.background = rampCss(next);
      send(id, graded({ colormap: next }));
    };
    const blendFrom = colorChooser(blendPanel, "from", blendEnd(0));
    const blendTo = colorChooser(blendPanel, "to", blendEnd(1));

    // palette: the colormaps on offer
    const palettePanel = el("div", "mapso-pop-panel", pop);
    const ramps = el("div", "mapso-ramps", palettePanel);
    const rampButtons = new Map();
    for (const cmap of colormaps) {
      const b = el("button", "mapso-ramp", ramps);
      b.type = "button";
      b.title = cmap.name;
      b.style.background = rampCss(cmap.colors);
      b.addEventListener("click", () => send(id, graded({ colormap: cmap.name })));
      rampButtons.set(cmap.name, b);
    }

    // swatches are (re)built on opening: the host's theme colours can change
    const choosers = [single, blendFrom, blendTo].filter(Boolean);
    function renderSwatches() {
      const colors = themeSwatches(container);
      for (const c of choosers) {
        c.swatches.replaceChildren();
        for (const color of colors) {
          const b = el("button", "mapso-swatch", c.swatches);
          b.type = "button";
          b.dataset.color = color;
          b.title = color;
          b.style.background = color;
          b.addEventListener("click", () => c.pick(color));
        }
      }
      if (current) drawColor(current);
    }

    const drawColor = (l) => {
      const c = l.color;
      const blend = Array.isArray(c.colormap);
      const mode = !c.ramp_only && c.by === null ? "single" : blend ? "blend" : "palette";
      for (const [m, b] of segButtons) b.classList.toggle("on", m === mode);
      if (byRow) byRow.hidden = mode === "single";
      setBy?.(c.by ?? c.last_by);
      singlePanel.hidden = mode !== "single";
      blendPanel.hidden = mode !== "blend";
      palettePanel.hidden = mode !== "palette";
      single?.set(c.solid);
      blendFrom.set(c.blend[0]);
      blendTo.set(c.blend[c.blend.length - 1]);
      blendPreview.style.background = rampCss(c.blend);
      for (const [cmapName, b] of rampButtons) b.classList.toggle("on", !blend && cmapName === c.colormap);
      const palette = colormapsNow.find((p) => p.name === c.colormap);
      const ramp = blend ? rampCss(c.colormap) : rampCss(palette?.colors);
      const look = mode === "single" ? c.solid : ramp;
      trigSwatch.style.background = look;
      swatch.style.background = look;
      const byLabel = (layer.color.by_options ?? []).find((o) => o.value === c.by)?.label ?? c.by;
      trigText.textContent = mode === "single" ? "single colour"
        : `${c.ramp_only ? "density" : byLabel} · ${blend ? "blend" : c.colormap}`;
      if (open) place();
    };

    const opacityBody = row(body, "Opacity");
    const setOpacity = slider(opacityBody, { min: 0, max: 1, step: 0.05 },
                              (v) => send(id, { opacity: v }));
    // a fade by a column (opacity_by): from a tenth of the opacity at its min to the
    // opacity at its max (heatmaps and extrusions can't)
    let setOpacityBy = null;
    if (layer.opacity_by_options) {
      const byRow = el("div", "mapso-layer-by", opacityBody);
      el("span", "", byRow).textContent = "faded by";
      setOpacityBy = columnSelect(byRow, layer.opacity_by_options, "nothing (fixed)",
                                  (v) => send(id, { opacity_by: v }));
    }

    const sizeUps = layer.sizes.map((spec) => {
      const sizeBody = row(body, spec.label);
      const setValue = slider(sizeBody, spec, (v) => send(id, { [spec.arg]: v }));
      let setSizeBy = null;
      if (spec.by_options) {
        const byRow = el("div", "mapso-layer-by", sizeBody);
        el("span", "", byRow).textContent = "scaled by";
        setSizeBy = columnSelect(byRow, spec.by_options, "nothing (fixed)",
                                 (v) => send(id, { [`${spec.arg}_by`]: v }));
      }
      return (s) => {
        setValue(s.value, s.max);
        setSizeBy?.(s.by);
      };
    });

    let setText = null;
    if (layer.text_options) {
      setText = columnSelect(row(body, "Label"), layer.text_options, "none",
                             (v) => send(id, { text_by: v }));
    }

    let colormapsNow = colormaps;
    ups.push((l, cmaps) => {
      setType?.(l.type);
      card.classList.toggle("off", !l.visible);
      toggle.checked = l.visible;
      current = l;
      colormapsNow = cmaps;
      drawColor(l);
      setOpacity(l.opacity);
      setOpacityBy?.(l.opacity_by);
      l.sizes.forEach((s, i) => sizeUps[i]?.(s));
      setText?.(l.text_by);
    });
    return (l, cmaps) => ups.forEach((u) => u(l, cmaps));
  };

  const showPicked = () => {
    const dropdown = model.get("layout") !== "list" && cards.length > 1;
    picker.hidden = !dropdown;
    for (const card of cards) card.hidden = dropdown && card.dataset.layer !== picked;
  };
  picker.addEventListener("change", () => {
    picked = picker.value;
    showPicked();
  });

  const draw = () => {
    const layers = model.get("layers") ?? [];
    const colormaps = model.get("colormaps") ?? [];
    labelEl.textContent = model.get("label") ?? "";
    labelStrip.hidden = !model.get("label");
    const key = shapeOf(layers, colormaps);
    if (key !== shapeKey) {
      shapeKey = key;
      busy.clear();
      for (const close of closers.splice(0)) close();
      for (const old of container.querySelectorAll(".mapso-color-pop")) old.remove();
      list.replaceChildren();
      cards = [];
      updaters = layers.map((l) => buildLayer(l, colormaps));
      if (!layers.length) el("p", "mapso-layers-empty", list).textContent = "No layers on this map yet.";
      optionList(picker, layers.map((l) => ({ value: l.id, label: l.label })));
      if (!layers.some((l) => l.id === picked)) picked = layers[0]?.id ?? null;
      if (picked !== null) picker.value = picked;
    }
    showPicked();
    layers.forEach((l, i) => updaters[i]?.(l, colormaps));
  };

  const events = ["change:layers", "change:colormaps", "change:label", "change:layout"];
  for (const ev of events) model.on(ev, draw);
  draw();
  return () => {
    for (const close of closers.splice(0)) close();
    for (const ev of events) model.off(ev, draw);
  };
}

const RENDERERS = {
  range: renderRange, category: renderCategory, select: renderSelect, layers: renderLayers,
};

function render({ model, el: root }) {
  const kind = model.get("control");
  const impl = RENDERERS[kind];
  if (impl === undefined) {
    root.textContent = `mapso: unknown control ${JSON.stringify(kind)}`;
    return;
  }
  return impl({ model, el: root });
}

export default { render };
