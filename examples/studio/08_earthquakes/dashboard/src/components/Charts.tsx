// @deno-types="npm:@types/react@19.3.0"
import type { ReactNode } from "react";
import { type MarimoTable, useMarimoValue } from "../lib/use-marimo-value.ts";

type Bin = { all: number; selected: number } & Record<string, number>;

const fmt = new Intl.NumberFormat("en");

/**
 * "Selected vs all" bars on ONE fixed scale: the whole catalogue is a grey bar that never
 * moves, and the selection fills it from the bottom in the accent colour. A selection is
 * a subset, so its bar is never taller than the grey one behind it.
 */
const Bars = ({ table, x, label, tick }: {
  table: MarimoTable<Bin> | undefined;
  x: string;
  label: string;
  tick: (value: number) => string;
}) => {
  const rows = table?.toArray() ?? [];
  if (rows.length === 0) return <p className="empty">No data yet</p>;
  const top = Math.max(...rows.map((r) => r.all), 1);
  const width = 100 / rows.length;
  const h = (count: number) => (count / top) * 40;
  const every = Math.max(1, Math.ceil(rows.length / 6));
  return (
    <figure className="bars" aria-label={label}>
      <div className="axis-peak">{fmt.format(top)}</div>
      <svg viewBox="0 0 100 40" preserveAspectRatio="none" role="img">
        {rows.map((r, i) => (
          <g key={r[x]}>
            <title>{`${tick(r[x])}: ${fmt.format(r.selected)} selected of ${fmt.format(r.all)}`}</title>
            <rect className="all" x={i * width} width={width * 0.86}
              y={40 - h(r.all)} height={h(r.all)} />
            <rect className="selected" x={i * width} width={width * 0.86}
              y={40 - h(r.selected)} height={h(r.selected)} />
          </g>
        ))}
      </svg>
      <figcaption>
        {rows.map((r, i) =>
          i % every === 0
            ? <span key={r[x]} style={{ left: `${i * width}%` }}>{tick(r[x])}</span>
            : null
        )}
      </figcaption>
    </figure>
  );
};

const ChartCard = ({ title, children }: { title: string; children: ReactNode }) => (
  <section className="card">
    <h2>{title}</h2>
    {children}
  </section>
);

// Studio authorises each mo-value selector statically, so every host spells its name out.
export const Distributions = () => {
  const magnitude = useMarimoValue<MarimoTable<Bin>>("magnitude_histogram");
  const depth = useMarimoValue<MarimoTable<Bin>>("depth_histogram");
  const years = useMarimoValue<MarimoTable<Bin>>("quakes_per_year");
  return (
    <div className="charts">
      <span ref={magnitude.hostRef} hidden mo-value="magnitude_histogram" />
      <span ref={depth.hostRef} hidden mo-value="depth_histogram" />
      <span ref={years.hostRef} hidden mo-value="quakes_per_year" />
      <p className="legend">
        <span className="key selected" /> quakes in the selection
        <span className="key all" /> all quakes
      </p>
      <ChartCard title="Magnitude">
        <Bars table={magnitude.value} x="magnitude" label="Magnitude distribution"
          tick={(v) => v.toFixed(1)} />
      </ChartCard>
      <ChartCard title="Depth (km)">
        <Bars table={depth.value} x="depth_km" label="Depth distribution"
          tick={(v) => `${v}`} />
      </ChartCard>
      <ChartCard title="Per year">
        <Bars table={years.value} x="year" label="Quakes per year" tick={(v) => `${v}`} />
      </ChartCard>
    </div>
  );
};

type Quake = {
  DateTime: Date | number;
  Magnitude: number;
  Depth: number;
  Latitude: number;
  Longitude: number;
  MagType: string;
  EventID: string | number;
};

const when = (value: Date | number) =>
  new Date(value).toISOString().slice(0, 16).replace("T", " ");

export const TopQuakes = () => {
  const { hostRef, value } = useMarimoValue<MarimoTable<Quake>>("top_quakes");
  const rows = value?.toArray() ?? [];
  return (
    <section className="card top-quakes">
      <span ref={hostRef} hidden mo-value="top_quakes" />
      <h2>Strongest in the selection</h2>
      {rows.length === 0 ? <p className="empty">Nothing selected</p> : (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th>When (UTC)</th>
                <th className="num">Mag</th>
                <th className="num">Depth km</th>
                <th className="num">Lat</th>
                <th className="num">Lon</th>
                <th>Event</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((q) => (
                <tr key={String(q.EventID)}>
                  <td>{when(q.DateTime)}</td>
                  <td className="num strong">{q.Magnitude.toFixed(1)} <small>{q.MagType}</small></td>
                  <td className="num">{q.Depth.toFixed(1)}</td>
                  <td className="num">{q.Latitude.toFixed(3)}</td>
                  <td className="num">{q.Longitude.toFixed(3)}</td>
                  <td className="mono">{String(q.EventID)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
};
