/// <reference path="./marimo-studio.d.ts" />
import { Kpis } from "./components/Kpis.tsx";
import { BuildingsMap, PlacesMap } from "./components/MapHost.tsx";

const NOTEBOOK_LABEL = "Overture Maps";

export const App = () => (
  <div className="page">
    <header className="page-header">
      <div>
        <p className="eyebrow">{NOTEBOOK_LABEL}</p>
        <h1>Overture explorer</h1>
        <p className="lede">
          London places from Overture's public GeoParquet. Coarse zooms come from a local
          pyramid, close zooms stream live. Click categories to filter; the numbers follow
          the viewport and the filter.
        </p>
      </div>
    </header>

    <section className="explorer">
      <div className="map-column">
        <div className="map-card">
          <PlacesMap />
        </div>
      </div>
      <aside className="side-column">
        <section className="card filter-card" aria-label="Category filter">
          <div className="card-heading">
            <h2>Category</h2>
            <p className="muted">
              Click a category to toggle it, alt-click to keep only that one. The coloured
              bars count what is in view.
            </p>
          </div>
          <marimo-cell name="category_filter" className="filter-host" />
        </section>
        <Kpis />
      </aside>
    </section>

    <section className="buildings" aria-label="Buildings">
      <div className="card-heading">
        <h2>Buildings, coloured by height</h2>
        <p className="muted">
          The City of London. Zoomed out, tiles carry the mean height per bin; zoomed in,
          every footprint is read live from Overture.
        </p>
      </div>
      <div className="buildings-grid">
        <div className="map-card">
          <BuildingsMap />
        </div>
        <section className="card">
          <marimo-cell name="buildings_info" className="info-host" />
        </section>
      </div>
    </section>
  </div>
);
