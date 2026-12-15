/// <reference path="./marimo-studio.d.ts" />
import { Booting } from "./components/Booting.tsx";
import { VesselsMap } from "./components/MapHost.tsx";
import { VesselOverview, type VesselOverviewValue } from "./components/VesselOverview.tsx";
import { ThemeToggle } from "./components/ThemeToggle.tsx";
import { useMarimoValue } from "./lib/use-marimo-value.ts";

// Inside the docs site (an iframe under the docs' own header and tabs) the way back is
// already on screen; opened on its own, the page links back.
const FRAMED = globalThis.self !== globalThis.top;

export const App = () => {
  // the clicked vessel; its first arrival also means the notebook has run once (Python
  // is up, the map is built), which ends the loading overlay
  const overview = useMarimoValue<VesselOverviewValue>("vessel_overview");
  return (
    <div className="page">
      <span ref={overview.hostRef} hidden mo-value="vessel_overview" />
      {/* the title and its text on the left, the clicked vessel beside them */}
      <header className="page-header">
        <div className="intro">
          <div className="title-row">
            <h1>Vessel trajectories</h1>
            {FRAMED ? null : (
              <nav className="header-actions">
                <ThemeToggle />
                <a className="button small" href="../../" target="_top">← mapso docs</a>
              </nav>
            )}
          </div>
          <p className="lede">
            Click a trajectory to follow that vessel for five days prior (first click sometimes takes longer),
            and filter that selection by time. Python reads all the data from a remote Github repo over HTTP,
            and this is purely WebAssembly in the browser. The logic is defined by this{" "}
            <a href="../../examples/vessels/marimo/" target="_top">notebook ↗</a>.
          </p>
        </div>

        <VesselOverview overview={overview.value} />
      </header>

      <div className="explorer">
        <section className="card map-card" aria-label="Map">
          <VesselsMap />
          <Booting ready={overview.value !== undefined} error={overview.error} />
        </section>
        <aside className="side">
          <section className="card filter-card">
            <h2>Filter</h2>
            <marimo-cell name="type_filter" />
          </section>
          <section className="card time-card">
            <h2>Time window</h2>
            <marimo-cell name="time_window" />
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
