import { useQuery } from "@tanstack/react-query";
import { Lightbulb } from "lucide-react";
import { Link } from "react-router-dom";
import { colorMap, TimeSeriesChart } from "@/components/charts";
import { useSelectedScan } from "@/components/ScanPicker";
import { Badge, Card, type Column, Empty, ErrorNote, FindingStatusBadge, FixtureNote, Loading, Meter, NodeStatusBadge, Note, PageHeader, PriorityBadge, Table } from "@/components/ui";
import { formatValue, PRIORITIES, words } from "@/lib/format";
import { useFilters } from "@/lib/hooks";
import { api } from "@/services/api";
import type { NodeMetric, NodeStatistics, NodesView, NodeWorkload, SeriesItem } from "@/types/api";

const metricOf = (node: { metrics: NodeMetric[] }, name: string) => node.metrics.find((m) => m.metric === name);
const none = <span className="text-ink-2">Not measured</span>;

/** Average as a bar, peak as text. */
export function UseCell({ metric, label }: { metric?: NodeMetric; label: string }) {
  if (!metric) return none;
  return (
    <>
      <Meter value={metric.stats.avg} text={metric.stats.text.avg} threshold={metric.threshold} label={`${label}, average`} />
      <span className="mt-0.5 block text-xs text-ink-2">Peak {metric.stats.text.max}</span>
    </>
  );
}

/** Rate or change over the window, in words. */
function trendText(m: NodeMetric): string {
  const { change } = m.stats;
  if (change === null) return "Too little data";
  if (change > 0.9 && change < 1.1) return "Steady";
  return `${change.toFixed(2)} × the start`;
}

const rowsOf = (w: NodeWorkload["cpu"], key: "avg" | "max") => (w ? w.text[key] : none);

/** One chart per measurement, with one line per node. */
function Compare({ view }: { view: NodesView }) {
  const colors = colorMap(view.nodes.map((n) => n.name));
  const charts = (["node_cpu_utilization", "node_memory_utilization", "node_disk_utilization", "node_network_receive"] as const).map((name) => {
    const measured = view.nodes.flatMap((n) => { const m = metricOf(n, name); return m ? [{ node: n.name, m }] : []; });
    const series = measured.map(({ node, m }): SeriesItem => ({ metric: name, component: node, title: `${m.title} for ${node}`, unit: m.unit, ref: m.ref, points: view.points[m.ref] ?? [] }));
    return { name, title: measured[0]?.m.title ?? "", threshold: measured[0]?.m.threshold, series };
  }).filter((c) => c.series.length > 0);
  return (
    <Card title="Nodes compared" note="Choose a node above for its details">
      <div className="grid gap-x-8 gap-y-6 lg:grid-cols-2">
        {charts.map((c) => <TimeSeriesChart key={c.name} title={c.title} series={c.series} colors={colors} {...(c.threshold ? { threshold: { label: "Threshold", value: c.threshold } } : {})} />)}
      </div>
    </Card>
  );
}

function CapacityRow({ label, c }: { label: string; c: NonNullable<NodeStatistics["capacity"]>["cpu"] }) {
  return (
    <div>
      <p className="mb-1 flex justify-between gap-3"><span className="font-medium">{label}</span><span className="text-xs text-ink-2">{c.requested_text} of {c.allocatable_text} reserved</span></p>
      <Meter value={c.ratio ?? 0} text={c.ratio === null ? "Unknown" : formatValue(c.ratio, "ratio")} label={`${label} reserved by pods`} threshold={0.9} />
    </div>
  );
}

/** Findings about the workloads of a node. Those about the node itself are listed by its `findings`. */
const workloadFindings = (view: NodesView, node: NodeStatistics) => view.findings.filter((f) => !node.findings.includes(f.number) && node.workloads.some((w) => w.name === f.component));

function FindingsCell({ workload, view }: { workload: NodeWorkload; view: NodesView }) {
  const findings = view.findings.filter((f) => f.component === workload.name);
  const worst = PRIORITIES.find((p) => findings.some((f) => f.priority === p));
  if (!worst) return <span className="text-ink-2">None</span>;
  return <Link className="inline-flex items-center gap-2 underline underline-offset-2" to={`/findings?scan=${view.scan_id}&resource=${encodeURIComponent(workload.name)}`}>{findings.length}<PriorityBadge priority={worst} /></Link>;
}

const workloadColumns = (view: NodesView): Column<NodeWorkload>[] => [
  { header: "Workload", cell: (w) => <><span className="font-medium">{w.name}</span><span className="block text-xs text-ink-2">{w.kind ? `${w.kind}${w.namespace ? ` in ${w.namespace}` : ""}` : "Seen in metrics only"}</span></> },
  { header: "Pods here", numeric: true, cell: (w) => <>{w.pods.length || "Unknown"}{w.pods_elsewhere > 0 && <span className="block text-xs text-ink-2">{w.pods_elsewhere} on other nodes</span>}</> },
  { header: "Restarts", numeric: true, cell: (w) => (w.pods.length ? w.pods.reduce((sum, p) => sum + p.restarts, 0) : "Unknown") },
  { header: "CPU average", numeric: true, cell: (w) => rowsOf(w.cpu, "avg") }, { header: "CPU peak", numeric: true, cell: (w) => rowsOf(w.cpu, "max") },
  { header: "Memory average", numeric: true, cell: (w) => rowsOf(w.memory, "avg") }, { header: "Memory peak", numeric: true, cell: (w) => rowsOf(w.memory, "max") },
  { header: "Findings", cell: (w) => <FindingsCell workload={w} view={view} /> },
];

const STATISTICS: Column<NodeMetric>[] = [
  { header: "Measurement", cell: (m) => <span className="font-medium">{m.title}</span> },
  ...([["Minimum", "min"], ["Average", "avg"], ["95th percentile", "p95"], ["Peak", "max"], ["Recent average", "recent_avg"]] as const)
    .map(([header, key]): Column<NodeMetric> => ({ header, numeric: true, cell: (m) => m.stats.text[key] })),
  { header: "Trend", cell: trendText },
  { header: "Samples", numeric: true, cell: (m) => m.stats.samples },
  { header: "Evidence", cell: (m) => <span className="font-mono text-xs text-ink-2">{m.ref}</span> },
];

function Detail({ node, view }: { node: NodeStatistics; view: NodesView }) {
  const line = (m: NodeMetric, component: string): SeriesItem => ({ metric: m.metric, component, title: `${m.title} for ${component}`, unit: m.unit, ref: m.ref, points: view.points[m.ref] ?? [] });
  const single = ["node_cpu_utilization", "node_memory_utilization", "node_disk_utilization"].flatMap((name) => metricOf(node, name) ?? []);
  const traffic = ([["node_network_receive", "Received"], ["node_network_transmit", "Sent"]] as const).flatMap(([name, label]) => { const m = metricOf(node, name); return m ? [line(m, label)] : []; });
  const findings = view.findings.filter((f) => node.findings.includes(f.number));
  const use = (["cpu", "memory"] as const).map((resource) => ({
    title: resource === "cpu" ? "CPU use by workload" : "Memory use by workload",
    series: node.workloads.flatMap((w): SeriesItem[] => { const u = w[resource]; return u ? [{ metric: resource, component: w.name, title: `${resource} for ${w.name}`, unit: u.unit, ref: u.ref, points: view.points[u.ref] ?? [] }] : []; }),
  }));
  const colors = colorMap(node.workloads.map((w) => w.name));
  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 pt-2">
        <h2 className="font-mono text-base font-semibold">{node.name}</h2>
        <NodeStatusBadge status={node.status} />
        {node.problems.map((p) => <Badge key={p} tone="serious">{words(p)}</Badge>)}
        <span className="text-ink-2">{[node.roles.map(words).join(", ") || (node.ref ? "Worker" : ""), node.kubelet && `kubelet ${node.kubelet}`].filter(Boolean).join(", ")}</span>
      </div>
      <div className="grid items-start gap-4 xl:grid-cols-[1fr_22rem] [&>*]:min-w-0">
        <Card title="Resource use">
          <div className="grid gap-x-8 gap-y-6 md:grid-cols-2">
            {single.map((m) => <TimeSeriesChart key={m.ref} title={m.title} series={[line(m, node.name)]} colors={new Map([[node.name, "var(--series-1)"]])} {...(m.threshold ? { threshold: { label: "Threshold", value: m.threshold } } : {})} />)}
            {traffic.length > 0 && <TimeSeriesChart title="Network traffic" series={traffic} colors={new Map([["Received", "var(--series-1)"], ["Sent", "var(--series-2)"]])} />}
          </div>
          {!single.length && !traffic.length && <p className="text-ink-2">Nothing was measured on this node in this scan.</p>}
        </Card>
        <div className="space-y-4">
          <Card title="Optimization">
            {node.advice.length ? (
              <ul className="space-y-3">{node.advice.map((a) => <li key={a.text} className="flex gap-2.5"><Lightbulb aria-hidden className="mt-0.5 size-4 shrink-0 text-ink-2" /><span>{a.text} <span className="font-mono text-xs text-ink-2">{a.refs.slice(0, 4).join(", ")}</span></span></li>)}</ul>
            ) : <p className="text-ink-2">The measurements of this window give no reason to change this node.</p>}
          </Card>
          <Card title="Findings about the node" flush>
            {findings.length ? (
              <ul className="divide-y divide-line">{findings.map((f) => (
                <li key={f.id} className="space-y-1.5 px-4 py-2.5"><Link className="block font-medium underline-offset-2 hover:underline" to={`/findings?scan=${view.scan_id}&finding=${f.id}`}>{f.title}</Link>
                  <span className="flex flex-wrap gap-1.5"><PriorityBadge priority={f.priority} />{f.status !== "open" && <FindingStatusBadge status={f.status} />}</span></li>
              ))}</ul>
            ) : <p className="p-4 text-ink-2">None. Findings about its workloads are in the table below.</p>}
          </Card>
          {node.capacity && <Card title="Reserved capacity"><div className="space-y-4"><CapacityRow label="CPU" c={node.capacity.cpu} /><CapacityRow label="Memory" c={node.capacity.memory} /></div></Card>}
        </div>
      </div>
      {node.metrics.length > 0 && <Card title="Statistics" flush><Table caption={`Statistics of ${node.name}`} rows={node.metrics} rowKey={(m) => m.ref} columns={STATISTICS} /></Card>}
      <Card title="Workloads on this node" flush>
        {node.workloads.length ? <Table caption={`Workloads on ${node.name}`} rows={node.workloads} rowKey={(w) => `${w.namespace ?? ""}/${w.name}`} columns={workloadColumns(view)} /> : <p className="p-4 text-ink-2">No workload of the scanned namespaces runs here.</p>}
        {use.some((u) => u.series.length > 0) && <div className="grid gap-x-8 gap-y-6 border-t border-line p-4 lg:grid-cols-2">{use.map((u) => u.series.length > 0 && <TimeSeriesChart key={u.title} title={u.title} series={u.series} colors={colors} />)}</div>}
      </Card>
      {node.notes.length > 0 && <Note><ul className="space-y-1">{node.notes.map((n) => <li key={n}>{n}</li>)}</ul></Note>}
    </div>
  );
}

export function Nodes() {
  const { id, scan, gate, picker } = useSelectedScan();
  const { get, set } = useFilters();
  const { data, error, refetch } = useQuery({ queryKey: ["nodes", id], queryFn: () => api.nodes(id ?? ""), enabled: Boolean(id) });
  const node = data?.nodes.find((n) => n.name === get("node"));
  const columns: Column<NodeStatistics>[] = [
    { header: "Node", cell: (n) => <button type="button" aria-pressed={n === node} className="text-left font-mono text-xs font-semibold underline underline-offset-2" onClick={() => { set({ node: n === node ? "" : n.name }); }}>{n.name}</button> },
    { header: "Status", cell: (n) => <NodeStatusBadge status={n.status} /> },
    { header: "CPU", cell: (n) => <UseCell metric={metricOf(n, "node_cpu_utilization")} label={`CPU use of ${n.name}`} /> },
    { header: "Memory", cell: (n) => <UseCell metric={metricOf(n, "node_memory_utilization")} label={`Memory use of ${n.name}`} /> },
    { header: "Disk", cell: (n) => <UseCell metric={metricOf(n, "node_disk_utilization")} label={`Disk use of ${n.name}`} /> },
    { header: "Received", numeric: true, cell: (n) => <span className="whitespace-nowrap">{metricOf(n, "node_network_receive")?.stats.text.avg ?? none}</span> },
    { header: "Sent", numeric: true, cell: (n) => <span className="whitespace-nowrap">{metricOf(n, "node_network_transmit")?.stats.text.avg ?? none}</span> },
    { header: "Workloads", numeric: true, cell: (n) => n.workloads.length },
    { header: "Findings", numeric: true, cell: (n) => (data ? n.findings.length + workloadFindings(data, n).length : 0) },
  ];
  return (
    <>
      <PageHeader title="Nodes" actions={picker}>Load, traffic, capacity and workloads of every node, measured during the scan.</PageHeader>
      {gate ?? (error ? <ErrorNote error={error} retry={() => void refetch()} /> : !data ? <Loading label="Loading nodes" />
        : !data.available ? <Empty title="This scan has no statistics per node">It was made by an older version. Run a new scan to see them.</Empty>
        : data.nodes.length === 0 ? <Empty title="This scan saw no nodes">Connect Kubernetes, or a Prometheus that collects node metrics.</Empty> : (
        <div className="space-y-4">
          {scan?.fixture_data && <FixtureNote />}
          <Card title="All nodes" note="Averages over the scan window" flush>
            <Table caption="Nodes" rows={data.nodes} rowKey={(n) => n.name} selected={node?.name} columns={columns} />
          </Card>
          {node ? <Detail key={node.name} node={node} view={data} /> : <Compare view={data} />}
        </div>
      ))}
    </>
  );
}
