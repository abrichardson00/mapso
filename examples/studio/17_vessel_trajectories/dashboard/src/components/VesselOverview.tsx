/** The notebook's `vessel_overview`: the clicked vessel, if any, and the time window. */
export type VesselOverviewValue = {
  window: [string, string];
  vessel: {
    name: string;
    type: string;
    mmsi: number;
    imo: string | null;
    status: string | null;
    last_seen: string;
    speed_knots: number | null;
    km_sailed: number | null;
    length_m: number | null;
  } | null;
};

const num = (value: number | null | undefined, digits: number) =>
  value === null || value === undefined
    ? "–"
    : value.toLocaleString("en", { maximumFractionDigits: digits, minimumFractionDigits: digits });

// the notebook's timestamps are UTC wall times (ISO text without a zone): shown as they are
const when = (iso: string) => {
  const d = new Date(`${iso.slice(0, 19)}Z`);
  return d.toLocaleString("en-GB", {
    weekday: "short", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit",
    timeZone: "UTC",
  });
};

/** The header's right half: who was clicked, in tiles like the earthquakes' summary. */
export const VesselOverview = ({ overview }: { overview: VesselOverviewValue | undefined }) => {
  const v = overview?.vessel ?? null;
  const window = overview ? `${when(overview.window[0])} – ${when(overview.window[1])} UTC` : "–";
  if (v === null) {
    return (
      <section className="kpis" aria-label="Clicked vessel">
        <div className="kpi lead wide">
          <span className="kpi-label">Clicked vessel</span>
          <strong className="muted">{overview ? "Click a trajectory" : "–"}</strong>
          <span className="kpi-note">
            {overview ? "on the map to follow that vessel for five days" : "loading"}
          </span>
        </div>
        {/* the vessel's tiles fill this space once one is clicked */}
        <div className="kpi wide" aria-hidden="true" />
      </section>
    );
  }
  return (
    <section className="kpis" aria-label="Clicked vessel">
      <div className="kpi lead">
        <span className="kpi-label">{v.type}</span>
        <strong className="name" title={v.name}>{v.name}</strong>
        <span className="kpi-note">
          MMSI {v.mmsi}{v.imo ? ` · ${v.imo}` : ""}
        </span>
      </div>
      <div className="kpi">
        <span className="kpi-label">Last seen</span>
        <strong className="small">{when(v.last_seen)} UTC</strong>
        <span className="kpi-note">{v.status ?? "status unknown"}</span>
      </div>
      <div className="kpi">
        <span className="kpi-label">Speed</span>
        <strong>{num(v.speed_knots, 1)}<small> kn</small></strong>
        <span className="kpi-note">length {num(v.length_m, 0)} m</span>
      </div>
      <div className="kpi">
        <span className="kpi-label">Sailed in 5 days</span>
        <strong>{num(v.km_sailed, 0)}<small> km</small></strong>
        <span className="kpi-note">shown: {window}</span>
      </div>
    </section>
  );
};
