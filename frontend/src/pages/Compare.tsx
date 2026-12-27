import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { Card, Empty, ErrorNote, Loading, Note, PageHeader, PriorityBadge, Select, Table } from "@/components/ui";
import { formatDate, formatValue, shortId, words } from "@/lib/format";
import { useEnvironments, useFilters, useReportScans } from "@/lib/hooks";
import { api } from "@/services/api";
import type { BriefFinding, MetricChange, Scan } from "@/types/api";

function Changes({ title, hint, items }: { title: string; hint: string; items: BriefFinding[] }) {
  return (
    <Card title={`${title} (${String(items.length)})`} note={hint} flush>
      {items.length === 0 ? <p className="px-4 py-2.5 text-ink-2">None</p> : (
        <ul className="divide-y divide-line">
          {items.map((f) => (
            <li key={f.fingerprint} className="flex items-start justify-between gap-3 px-4 py-2 text-sm">
              <span>{f.title}{f.previous_priority && f.previous_priority !== f.priority && <span className="block text-xs text-ink-2">Was {f.previous_priority}</span>}</span>
              <PriorityBadge priority={f.priority} />
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

export function changeText(m: MetricChange): string {
  if (m.before === null) return "Only in the second scan";
  if (m.after === null) return "Only in the first scan";
  if (m.unit === "ratio") {
    // A relative change of a percentage reads like a difference in points, so say points.
    const points = (m.change ?? 0) * 100;
    return Math.abs(points) < 0.05 ? "No change" : `${points > 0 ? "+" : ""}${points.toFixed(1)} points`;
  }
  if (m.change_ratio === null) return m.change ? `${m.change > 0 ? "+" : ""}${formatValue(m.change, m.unit)}` : "No change";
  const percent = m.change_ratio * 100;
  if (Math.abs(percent) < 1) return "No change";
  return m.change_ratio >= 1 ? `${(m.change_ratio + 1).toFixed(1)} times as high` : `${percent > 0 ? "+" : ""}${percent.toFixed(0)}%`;
}

const GROUPS: Record<string, string> = { latency: "Latency changes", errors: "Error changes", resources: "Resource changes", traffic: "Traffic changes" };
const state = (w: { ready: number; desired: number; restarts: number } | null) => w ? `${String(w.ready)} of ${String(w.desired)} ready, ${String(w.restarts)} restarts` : "Not seen";
const option = (s: Scan) => ({ value: s.id, label: `${formatDate(s.window_end)} (${shortId(s.id)})` });

export function Compare() {
  const environments = useEnvironments();
  const { get, set } = useFilters();
  const environment = get("environment"), base = get("base"), target = get("target");
  const { scans, error: listError } = useReportScans();
  const chosen = environment || scans?.[0]?.environment_id || "";
  const available = (scans ?? []).filter((s) => s.environment_id === chosen);
  const newest = available[0]?.id, previous = available[1]?.id;
  useEffect(() => {
    if (!base && !target && newest && previous) set({ base: previous, target: newest });
  }, [base, target, newest, previous, set]);
  const { data, error, refetch } = useQuery({ queryKey: ["compare", base, target], queryFn: () => api.compare(base, target), enabled: Boolean(base && target && base !== target) });
  const failure = listError ?? error;
  return (
    <>
      <PageHeader title="Compare scans">See what changed between two scans of the same environment.</PageHeader>
      <div className="mb-4 grid gap-3 rounded-md border border-line bg-surface p-3 sm:grid-cols-3">
        <Select label="Environment" value={chosen} onValue={(v) => { set({ environment: v, base: "", target: "" }); }} options={(environments.data ?? []).map((e) => ({ value: e.id, label: e.name }))} />
        <Select label="First scan" value={base} onValue={(v) => { set({ base: v }); }} options={[{ value: "", label: "Choose a scan" }, ...available.map(option)]} />
        <Select label="Second scan" value={target} onValue={(v) => { set({ target: v }); }} options={[{ value: "", label: "Choose a scan" }, ...available.map(option)]} />
      </div>
      {failure ? <ErrorNote error={failure} retry={() => void refetch()} /> : !scans ? <Loading />
        : available.length < 2 ? <Empty title="Two finished scans are needed">Run another scan of this environment to compare it with the first.</Empty>
        : base === target || !base || !target ? <Empty title="Choose two different scans" /> : !data ? <Loading label="Comparing" /> : (
          <div className="space-y-4">
            {data.notes.map((n) => <Note key={n} tone={data.windows_comparable ? "neutral" : "warning"}>{n}</Note>)}
            <div className="grid items-start gap-4 md:grid-cols-2">
              <Changes title="New" hint="In the second scan only." items={data.new} />
              <div className="space-y-4">
              <Changes title="Resolved" hint="Checked again and no longer found." items={data.resolved} />
              <Changes title="Persistent" hint="In both scans." items={data.persistent} />
              {data.not_rechecked.length > 0 && <Changes title="Not checked again" hint="The second scan lacked the source or agent, so these may still be open." items={data.not_rechecked} />}
              </div>
            </div>
            {Object.entries(data.metrics).map(([group, rows]) => rows.length > 0 && (
              <Card key={group} title={GROUPS[group] ?? words(group)} flush>
                <Table caption={`${words(group)} changes`} rows={rows} rowKey={(m) => m.title} columns={[
                  { header: "Measurement", cell: (m) => m.title }, { header: "First scan", numeric: true, cell: (m) => formatValue(m.before, m.unit) },
                  { header: "Second scan", numeric: true, cell: (m) => formatValue(m.after, m.unit) }, { header: "Change", numeric: true, cell: (m) => <span className="font-medium">{changeText(m)}</span> },
                ]} />
              </Card>
            ))}
            {data.workloads.length > 0 && <Card title="Workload health" flush><Table caption="Workload health" rows={data.workloads} rowKey={(w) => w.name} columns={[
              { header: "Workload", cell: (w) => w.name }, { header: "First scan", cell: (w) => state(w.before) }, { header: "Second scan", cell: (w) => state(w.after) },
            ]} /></Card>}
          </div>
        )}
    </>
  );
}
