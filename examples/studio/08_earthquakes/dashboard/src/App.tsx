/// <reference path="./marimo-studio.d.ts" />
import { Distributions } from "./components/Charts.tsx";
import { QuakesMap } from "./components/MapHost.tsx";
import { Summary } from "./components/Summary.tsx";
import { ThemeToggle } from "./components/ThemeToggle.tsx";

// Inside the docs site's Demos page (an iframe under the docs' own header and tabs) the
// way back is already on screen; opened on its own, the page links back.
const FRAMED = globalThis.self !== globalThis.top;

export const App = () => (
  <div className="page">
    <header className="page-header">
      <div>
        <p className="eyebrow">mapso · running in your browser</p>
        <h1>California earthquakes</h1>
        <p className="lede">
          64,000 quakes since 1990. Pan and zoom, brush the time histogram, restyle the
          quakes, draw a polygon or click a quake: every number here is a DuckDB query run
          by Python in WebAssembly, with no server behind the page.
        </p>
      </div>
      <nav className="header-actions">
        {/* inside the docs, the docs' own header switches the theme (lib/theme.ts follows it) */}
        {FRAMED ? null : <ThemeToggle />}
        <a className="button" href="../../demos/08_earthquakes/" target="_top">
          Open as a notebook
        </a>
        {FRAMED ? null : <a className="button" href="../../" target="_top">← mapso docs</a>}
      </nav>
    </header>

    <Summary />

    <div className="explorer">
      <section className="card map-card" aria-label="Map">
        <QuakesMap />
      </section>
      <aside className="side">
        <section className="card">
          <h2>Select by</h2>
          <marimo-cell name="selection_mode" />
          <p className="hint">
            Draw a polygon (top left of the map) or click a quake, then pick it here.
          </p>
        </section>
        <section className="card">
          <h2>When</h2>
          <marimo-cell name="time_filter" />
        </section>
        <section className="card">
          <h2>Style</h2>
          <marimo-cell name="layer_style" />
        </section>
      </aside>
    </div>

    <Distributions />
  </div>
);
