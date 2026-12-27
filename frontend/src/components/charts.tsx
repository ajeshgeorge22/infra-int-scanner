import { useId, useState } from "react";
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { formatValue, PRIORITIES, words } from "@/lib/format";
import type { Point, Priority, SeriesItem } from "@/types/api";

const SLOTS = ["--series-1", "--series-2", "--series-3", "--series-4", "--series-5", "--series-6"];
export const MAX_SERIES = SLOTS.length;

/** Color follows the component, so it keeps its color in every chart of a scan. */
export function colorMap(components: string[]): Map<string, string> {
  return new Map([...new Set(components)].sort().map((name, i) => [name, i < SLOTS.length ? `var(${SLOTS[i] ?? ""})` : "var(--line-strong)"]));
}

/** The series with the highest peaks, in their original order, each with a color of its own. That is the color of its
 *  component, unless the component has none or another line of this chart already uses it. */
export function chooseSeries(series: SeriesItem[], colors: Map<string, string>): { item: SeriesItem; color: string }[] {
  const peak = (s: SeriesItem) => s.points.reduce((top, p) => Math.max(top, p[1]), -Infinity);
  const highest = new Set([...series].sort((a, b) => peak(b) - peak(a)).slice(0, MAX_SERIES));
  const free = new Set(SLOTS.map((slot) => `var(${slot})`));
  const own = series.filter((s) => highest.has(s)).map((item) => {
    const color = colors.get(item.component);
    return { item, color: color && free.delete(color) ? color : undefined };
  });
  const rest = [...free];
  return own.map(({ item, color }) => ({ item, color: color ?? rest.shift() ?? "var(--line-strong)" }));
}

const clock = (seconds: number) => new Date(seconds * 1000).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });

const TIME_STEPS = [60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 172800, 604800];

/** Evenly spaced full minutes or hours in local time, at most five. */
export function timeTicks(start: number, end: number): number[] | undefined {
  const step = TIME_STEPS.find((s) => (end - start) / s <= 4) ?? Math.ceil((end - start) / 4 / 604800) * 604800;
  const offset = new Date(start * 1000).getTimezoneOffset() * 60;
  const ticks = [];
  for (let t = Math.ceil((start - offset) / step) * step + offset; t <= end; t += step) ticks.push(t);
  return ticks.length > 1 ? ticks : undefined;
}

/** Axis steps of 1, 2 or 5 times a power of ten, in the unit the reader sees. */
export function niceTicks(max: number, unit: string | null): number[] {
  if (max <= 0) return [0, 1];
  const base = unit?.startsWith("bytes") ? 1024 ** Math.floor(Math.log(max) / Math.log(1024)) : 1;
  const top = max / base;
  const power = 10 ** Math.floor(Math.log10(top / 4));
  const step = ([1, 2, 5, 10].find((m) => m * power * 4 >= top) ?? 10) * power;
  const count = Math.ceil(top / step - 1e-9);
  return Array.from({ length: count + 1 }, (_, i) => i * step * base);
}

export function TimeSeriesChart({ title, series, colors, threshold }: {
  title: string; series: SeriesItem[]; colors: Map<string, string>; threshold?: { label: string; value: number };
}) {
  const [asTable, setAsTable] = useState(false);
  const id = useId();
  const chosen = chooseSeries(series, colors);
  const shown = chosen.map((c) => c.item);
  const unit = shown[0]?.unit ?? null;
  const rows = new Map<number, Record<string, number>>();
  shown.forEach((s, i) => {
    for (const [t, v] of s.points) rows.set(t, { ...rows.get(t), t, [`s${String(i)}`]: v });
  });
  const data = [...rows.values()].sort((a, b) => (a.t ?? 0) - (b.t ?? 0));
  const max = Math.max(...shown.flatMap((s) => s.points.map((p) => p[1])), threshold?.value ?? 0, 0);
  const ticks = niceTicks(max, unit);
  const times = timeTicks(data[0]?.t ?? 0, data.at(-1)?.t ?? 0);
  const name = (s: SeriesItem) => s.title.split(" for ")[1] ?? s.component;

  return (
    <figure aria-labelledby={id} className="avoid-break min-w-0">
      <div className="mb-2 flex items-baseline justify-between gap-3">
        <figcaption id={id} className="text-sm font-medium">{title}</figcaption>
        <button type="button" className="no-print text-xs text-ink-2 underline-offset-2 hover:underline" aria-pressed={asTable} onClick={() => { setAsTable(!asTable); }}>
          {asTable ? "Show chart" : "Show as table"}
        </button>
      </div>
      {shown.length > 1 && (
        <ul className="mb-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-2">
          {chosen.map(({ item: s, color }) => (
            <li key={s.ref} className="flex items-center gap-1.5">
              <span aria-hidden className="h-0.5 w-4 rounded" style={{ background: color }} />{name(s)}
            </li>
          ))}
        </ul>
      )}
      {asTable ? (
        <div className="max-h-56 overflow-auto" tabIndex={0} role="region" aria-label={`${title}, table`}>
          <table className="w-full text-xs tabular-nums">
            <thead><tr className="text-left text-ink-2"><th scope="col" className="py-1">Time</th>{shown.map((s) => <th key={s.ref} scope="col" className="px-2 py-1 text-right">{name(s)}</th>)}</tr></thead>
            <tbody>
              {data.map((row) => (
                <tr key={row.t} className="border-t border-line">
                  <td className="py-1">{clock(row.t ?? 0)}</td>
                  {shown.map((s, i) => <td key={s.ref} className="px-2 py-1 text-right">{row[`s${String(i)}`] === undefined ? "No data" : formatValue(row[`s${String(i)}`], unit)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="h-44">
          <ResponsiveContainer width="100%" height="100%">
            <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 0 }}>
              <CartesianGrid vertical={false} stroke="var(--grid)" />
              <XAxis dataKey="t" type="number" domain={["dataMin", "dataMax"]} tickFormatter={clock} tick={{ fill: "var(--ink-2)", fontSize: 11 }} tickLine={false} axisLine={{ stroke: "var(--line)" }} {...(times ? { ticks: times } : {})} minTickGap={12} />
              <YAxis ticks={ticks} domain={[0, ticks.at(-1) ?? 1]} tickFormatter={(v: number) => formatValue(v, unit?.startsWith("bytes") || unit === "s" || unit === "ratio" ? unit : null)} tick={{ fill: "var(--ink-2)", fontSize: 11 }} tickLine={false} axisLine={false} width={64} />
              <Tooltip
                cursor={{ stroke: "var(--line-strong)" }}
                content={({ active, label }) => {
                  const row = active ? rows.get(Number(label)) : undefined;
                  if (!row) return null;
                  return (
                    <div className="rounded-md border border-line bg-surface px-3 py-2 text-xs shadow-md">
                      <p className="mb-1 text-ink-2">{clock(Number(label))}</p>
                      {chosen.map(({ item: s, color }, i) => row[`s${String(i)}`] !== undefined && (
                        <p key={s.ref} className="flex items-center gap-2">
                          <span aria-hidden className="h-0.5 w-3" style={{ background: color }} />
                          <strong className="tabular-nums">{formatValue(row[`s${String(i)}`], unit)}</strong>
                          <span className="text-ink-2">{name(s)}</span>
                        </p>
                      ))}
                      {threshold && <p className="mt-1 text-ink-2">{threshold.label}: {formatValue(threshold.value, unit)}</p>}
                    </div>
                  );
                }}
              />
              {threshold && (
                <ReferenceLine y={threshold.value} stroke="var(--ink-2)" strokeWidth={1.5} strokeDasharray="6 4"
                  label={{ value: `${threshold.label} ${formatValue(threshold.value, unit)}`, position: "insideTopRight", fill: "var(--ink-2)", fontSize: 11 }} />
              )}
              {chosen.map(({ item: s, color }, i) => (
                <Line key={s.ref} dataKey={`s${String(i)}`} stroke={color} strokeWidth={2} strokeLinecap="round" strokeLinejoin="round" dot={false} activeDot={{ r: 4, stroke: "var(--surface)", strokeWidth: 2 }} isAnimationActive={false} connectNulls={false} />
              ))}
            </LineChart>
          </ResponsiveContainer>
        </div>
      )}
      {series.length > shown.length && <p className="mt-1 text-xs text-ink-2">Showing the {shown.length} highest of {series.length} series. The report lists all of them.</p>}
    </figure>
  );
}

export function Sparkline({ points, label }: { points: Point[]; label: string }) {
  if (points.length < 2) return null;
  const values = points.map((p) => p[1]);
  const min = Math.min(...values, 0);
  const span = Math.max(...values) - min || 1;
  const path = values.map((v, i) => `${i ? "L" : "M"}${((i / (values.length - 1)) * 100).toFixed(1)},${(26 - ((v - min) / span) * 24).toFixed(1)}`).join("");
  return (
    <svg viewBox="0 0 100 28" preserveAspectRatio="none" role="img" aria-label={label} className="mt-2 h-7 w-full">
      <path d={path} fill="none" stroke="var(--line-strong)" strokeWidth={1.5} vectorEffect="non-scaling-stroke" strokeLinejoin="round" />
    </svg>
  );
}

const PRIORITY_COLOR: Record<Priority, string> = {
  critical: "var(--critical)", high: "var(--serious)", medium: "var(--warning)", low: "var(--line-strong)", informational: "var(--line)",
};

export function PriorityBars({ counts }: { counts: Partial<Record<Priority, number>> }) {
  const max = Math.max(1, ...Object.values(counts));
  return (
    <dl className="grid grid-cols-[auto_1fr_auto] items-center gap-x-3 gap-y-2.5 text-sm">
      {PRIORITIES.map((p) => (
        <div key={p} className="contents">
          <dt>{words(p)}</dt>
          <dd aria-hidden className="h-3.5"><div className="h-full rounded-r" style={{ width: `${String(((counts[p] ?? 0) / max) * 100)}%`, background: PRIORITY_COLOR[p] }} /></dd>
          <dd className="text-right font-medium tabular-nums">{counts[p] ?? 0}</dd>
        </div>
      ))}
    </dl>
  );
}
