// @deno-types="npm:@types/react@19.3.0"
import { useEffect, useState } from "react";
import type { MarimoValueError } from "../lib/use-marimo-value.ts";

// past this, say that something may be wrong (a first visit is ~10-30 s)
const SLOW_S = 90;

/**
 * Shown over the map until the notebook has run once: the page is up at once, but
 * Python (Pyodide), DuckDB and mapso still have to load into the tab, then the notebook
 * builds the map. The spinner makes it plain the page has not hung; only a very slow
 * start (or an error) adds a way out.
 */
export const Booting = ({ ready, error }: { ready: boolean; error?: MarimoValueError }) => {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    if (ready) return;
    const start = performance.now();
    const timer = setInterval(() => setSeconds(Math.floor((performance.now() - start) / 1000)), 1000);
    return () => clearInterval(timer);
  }, [ready]);
  if (ready) return null;

  if (error) {
    return (
      <div className="booting" role="alert">
        <p className="booting-title">The notebook stopped with an error</p>
        <p className="booting-note">{error.message}</p>
        <button type="button" className="button small" onClick={() => location.reload()}>
          Reload
        </button>
      </div>
    );
  }
  return (
    <div className="booting" role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" />
      <p className="booting-title">Starting Python in the browser and downloading data…</p>
      {seconds >= SLOW_S
        ? (
          <p className="booting-note">
            Taking longer than usual.{" "}
            <button type="button" className="link" onClick={() => location.reload()}>Reload</button>
            {" "}if nothing changes.
          </p>
        )
        : null}
    </div>
  );
};
