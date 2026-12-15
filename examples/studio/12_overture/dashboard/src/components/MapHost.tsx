// @deno-types="npm:@types/react@19.3.0"
import { useEffect, useRef } from "react";

/** Find MapLibre's canvas beneath a host, looking through open shadow roots. */
const findMapCanvas = (
  root: Element | ShadowRoot,
): HTMLCanvasElement | null => {
  const direct = root.querySelector<HTMLCanvasElement>(
    "canvas.maplibregl-canvas",
  );
  if (direct !== null) return direct;
  for (const element of root.querySelectorAll("*")) {
    if (element.shadowRoot !== null) {
      const nested = findMapCanvas(element.shadowRoot);
      if (nested !== null) return nested;
    }
  }
  return null;
};

/** True when MapLibre's canvas matches its map container (within a device pixel). */
const canvasFitsMap = (canvas: HTMLCanvasElement): boolean => {
  const map = canvas.closest<HTMLElement>(".maplibregl-map");
  if (map === null) return true;
  const ratio = globalThis.devicePixelRatio || 1;
  return Math.abs(canvas.width - map.clientWidth * ratio) <= ratio &&
    Math.abs(canvas.height - map.clientHeight * ratio) <= ratio;
};

/**
 * Host the notebook's map cell.
 *
 * Studio initialises native output before it is laid out, so MapLibre measures a 0x0
 * container and falls back to a 400x300 canvas. MapLibre watches the container with a
 * ResizeObserver but ignores that observer's first callback, and attaching the sized
 * output is the only callback that ever comes. Changing the host's width by one pixel
 * and restoring it gives the observer a real change, after which MapLibre resizes
 * itself. The check runs every half second after the cell reports ready until the canvas
 * fits (or 20 s pass), and again when the host's own box changes.
 */
const useMapHost = () => {
  const hostRef = useRef<HTMLElement>(null);

  useEffect(() => {
    const host = hostRef.current;
    if (host === null) return;
    let timer: number | undefined;
    const stop = () => {
      if (timer !== undefined) globalThis.clearInterval(timer);
      timer = undefined;
    };
    // The restore is delayed so layout and the observer see both sizes: a restore in the
    // next animation frame runs before layout, and the two changes cancel out.
    const jolt = () => {
      host.style.paddingRight = "1px";
      globalThis.setTimeout(() => {
        host.style.paddingRight = "";
      }, 120);
    };
    const settle = () => {
      stop();
      const started = performance.now();
      timer = globalThis.setInterval(() => {
        const canvas = findMapCanvas(host);
        if (canvas !== null && canvasFitsMap(canvas)) return stop();
        if (performance.now() - started > 20_000) return stop();
        if (canvas !== null) jolt();
      }, 500);
    };
    host.addEventListener("marimo-cell-ready", settle);
    host.addEventListener("marimo-cell-updated", settle);
    const observer = new ResizeObserver(settle);
    observer.observe(host);
    return () => {
      host.removeEventListener("marimo-cell-ready", settle);
      host.removeEventListener("marimo-cell-updated", settle);
      observer.disconnect();
      stop();
    };
  }, []);

  return hostRef;
};

// Studio resolves <marimo-cell> names statically, so each host spells its cell name out.
export const PlacesMap = () => {
  const hostRef = useMapHost();
  return <marimo-cell ref={hostRef} name="places_map" className="map-host" />;
};

export const BuildingsMap = () => {
  const hostRef = useMapHost();
  return <marimo-cell ref={hostRef} name="buildings_map" className="map-host" />;
};
