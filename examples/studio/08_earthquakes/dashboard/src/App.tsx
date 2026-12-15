/// <reference path="./marimo-studio.d.ts" />
import { Booting } from "./components/Booting.tsx";
import { QuakesMap } from "./components/MapHost.tsx";
import { type SelectionSummary, Summary } from "./components/Summary.tsx";
import { ThemeToggle } from "./components/ThemeToggle.tsx";
import { useMarimoValue } from "./lib/use-marimo-value.ts";

// Inside the docs site's Demos page (an iframe under the docs' own header and tabs) the
// way back is already on screen; opened on its own, the page links back.
const FRAMED = globalThis.self !== globalThis.top;

export const App = () => {
  // the notebook's headline numbers; their first arrival also means the notebook has run
  // once (Python is up, the map is built), which ends the loading overlay
  const summary = useMarimoValue<SelectionSummary>("selection_summary");
  return (
    <div className="page">
      <span ref={summary.hostRef} hidden mo-value="selection_summary" />
      {/* the title and its text on the left, the selection's numbers beside them */}
      <header className="page-header">
        <div className="intro">
          <div className="title-row">
            <h1>California earthquakes</h1>
            {/* inside the docs, the docs' own header is the way back and switches the
                theme (lib/theme.ts follows it); opened on its own, the page has both */}
            {FRAMED ? null : (
              <nav className="header-actions">
                <ThemeToggle />
                <a className="button small" href="../../" target="_top">← mapso docs</a>
              </nav>
            )}
          </div>
          <p className="lede">
            64,000 quakes since 1990. Pan and zoom, drag ranges on the histograms, restyle the
            layer, draw a polygon or click a quake. Every number here is a DuckDB query run
            by Python in WebAssembly in the browser. The logic is defined by this {" "}
            <a href="../../examples/earthquakes/marimo/" target="_top">notebook ↗</a>.
          </p>
        </div>

        <Summary summary={summary.value} />
      </header>

      <div className="explorer">
        <section className="card map-card" aria-label="Map">
          <QuakesMap />
          <Booting ready={summary.value !== undefined} error={summary.error} />
        </section>
        <aside className="side">
          {/* the control's own label ("Select by") is this card's title */}
          <section className="card select-card" aria-label="Select by">
            <marimo-cell name="selection_mode" />
            <p className="hint">
              Draw a polygon (top left of the map) or click a quake, then pick it here.
            </p>
          </section>
          <section className="card filter-card">
            <h2>Filter</h2>
            <marimo-cell name="time_filter" />
            <marimo-cell name="magnitude_filter" />
          </section>
          <section className="card style-card">
            <h2>Style</h2>
            <marimo-cell name="layer_style" />
          </section>
        </aside>
      </div>

    </div>
  );
};
