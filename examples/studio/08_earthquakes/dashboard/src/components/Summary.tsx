import { useMarimoValue } from "../lib/use-marimo-value.ts";

type SelectionSummary = {
  scope: "viewport" | "polygons" | "click";
  polygons: number;
  count: number;
  total: number;
  share: number;
  max_magnitude: number | null;
  mean_magnitude: number | null;
  mean_depth_km: number | null;
  first: string | null;
  last: string | null;
  time_filtered: boolean;
};

const fmt = new Intl.NumberFormat("en");
const SCOPES = {
  viewport: "Quakes in view",
  polygons: "Quakes in the drawn polygons",
  click: "Quakes at the clicked point",
};

const year = (iso: string | null) => (iso ? iso.slice(0, 4) : "–");
const num = (value: number | null, digits: number) =>
  value === null ? "–" : value.toFixed(digits);

/** The headline numbers (the notebook's `selection_summary`), one tile each. */
export const Summary = () => {
  const { hostRef, value: s } = useMarimoValue<SelectionSummary>("selection_summary");
  return (
    <section className="kpis" aria-label="Selection summary">
      <span ref={hostRef} hidden mo-value="selection_summary" />
      <div className="kpi lead">
        <span className="kpi-label">{s ? SCOPES[s.scope] : "Selection"}</span>
        <strong>{s ? fmt.format(s.count) : "–"}</strong>
        <span className="kpi-note">
          {s ? `${(s.share * 100).toFixed(1)}% of ${fmt.format(s.total)}` : "loading"}
          {s?.time_filtered ? " · time filter on" : ""}
        </span>
      </div>
      <div className="kpi">
        <span className="kpi-label">Largest magnitude</span>
        <strong>{num(s?.max_magnitude ?? null, 1)}</strong>
        <span className="kpi-note">mean {num(s?.mean_magnitude ?? null, 2)}</span>
      </div>
      <div className="kpi">
        <span className="kpi-label">Mean depth</span>
        <strong>{num(s?.mean_depth_km ?? null, 1)}<small> km</small></strong>
        <span className="kpi-note">below the surface</span>
      </div>
      <div className="kpi">
        <span className="kpi-label">Time span</span>
        <strong>{s ? `${year(s.first)}–${year(s.last)}` : "–"}</strong>
        <span className="kpi-note">first to last selected</span>
      </div>
    </section>
  );
};
