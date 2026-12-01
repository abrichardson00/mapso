/// <reference path="../marimo-studio.d.ts" />
import {
  type MarimoValueError,
  useMarimoValue,
} from "../lib/use-marimo-value.ts";
import { formatInteger } from "../lib/format.ts";

/** Shape of the notebook's `places_summary` cell (plain JSON). */
type PlacesSummary = {
  in_view: number;
  selected_categories: number;
  categories: number;
  streaming_blocked: boolean;
  regime: string;
  release: string;
  top: { category: string; count: number }[];
};

type TileProps = { label: string; value: string; detail?: string };

const Tile = ({ label, value, detail }: TileProps) => (
  <div className="kpi">
    <span className="kpi-label">{label}</span>
    <strong className="kpi-value">{value}</strong>
    {detail === undefined ? null : <span className="kpi-detail">{detail}</span>}
  </div>
);

const ErrorNote = ({ error }: { error: MarimoValueError }) => (
  <p className="value-error" role="alert">
    {error.message}
  </p>
);

/** Headline numbers for the places in view, driven by `places_summary`. */
export const Kpis = () => {
  const { hostRef, value: summary, error } = useMarimoValue<PlacesSummary>(
    "places_summary",
  );
  const top = summary?.top ?? [];
  const max = Math.max(1, ...top.map((row) => row.count));

  return (
    <section
      className="card kpis"
      aria-label="Places in view"
      aria-busy={summary === undefined && error === undefined}
      data-marimo-lens-label="Places in view"
      data-marimo-lens-render-source='{"path":"src/components/Kpis.tsx","symbol":"Kpis"}'
    >
      <span ref={hostRef} hidden mo-value="places_summary" />
      <div className="card-heading">
        <h2>Places in view</h2>
        <p className="muted">
          {summary
            ? `${summary.regime} · release ${summary.release}`
            : "Waiting for the notebook…"}
        </p>
      </div>
      {error ? <ErrorNote error={error} /> : null}
      <div className="kpi-grid">
        <Tile
          label="Places"
          value={formatInteger(summary?.in_view)}
          detail={summary?.streaming_blocked
            ? "viewport too wide to stream: finest local tile"
            : undefined}
        />
        <Tile
          label="Categories"
          value={summary
            ? `${summary.selected_categories} of ${summary.categories}`
            : "–"}
          detail="selected"
        />
      </div>
      <h3 className="list-heading">Top categories in view</h3>
      {top.length === 0 ? <p className="empty">Nothing in view</p> : (
        <ol className="category-list" data-testid="top-categories">
          {top.map((row) => (
            <li key={row.category}>
              <span className="category-name" title={row.category}>
                {row.category}
              </span>
              <span className="category-bar">
                <i style={{ width: `${(row.count / max) * 100}%` }} />
              </span>
              <span className="category-count">{formatInteger(row.count)}</span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
};
