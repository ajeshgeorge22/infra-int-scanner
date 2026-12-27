import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { colorMap, PriorityBars, Sparkline, TimeSeriesChart } from "@/components/charts";
import { buttonClass, Card, Empty, ErrorNote, FindingStatusBadge, FixtureNote, HealthBadge, Loading, NodeStatusBadge, Note, PageHeader, PriorityBadge, Select, Stat, StatStrip, StatusBadge, Table } from "@/components/ui";
import { formatDate, formatDuration, formatValue, PRIORITIES, shortId, timeAgo, totalFindings } from "@/lib/format";
import { useEnvironments, useFilters, useReportScans } from "@/lib/hooks";
import { UseCell } from "@/pages/Nodes";
import { api } from "@/services/api";
import type { FindingRow, Kpi, Overview as OverviewData, Scan, SeriesItem } from "@/types/api";

type Latest = NonNullable<OverviewData["latest"]>;
const link = "underline-offset-2 hover:underline";
const more = "text-xs font-medium underline underline-offset-2";

function KpiTile({ kpi, scanId }: { kpi: Kpi; scanId: string }) {
  const [name] = kpi.title.split(" for ");
  return (
    <Link to={`/reports?scan=${scanId}`} className="min-w-0 flex-1 basis-60 bg-surface px-4 py-3 outline-offset-[-2px] hover:bg-sunken">
      <p className="truncate text-xs text-ink-2">{name}</p>
      <p className="mt-0.5 text-lg font-semibold tabular-nums">{formatValue(kpi.recent, kpi.unit)}</p>
      <p className="truncate text-xs text-ink-2" title={`${kpi.component}, ${formatValue(kpi.early, kpi.unit)} at the start`}>{kpi.component}, {formatValue(kpi.early, kpi.unit)} at the start</p>
      <Sparkline points={kpi.points} label={`${kpi.title} over the scan window`} />
    </Link>
  );
}

const TRENDS = [["cpu_saturation", "CPU use against limit"], ["memory_saturation", "Memory use against limit"]] as const;
const KPI_ORDER = ["error_ratio", "latency_p95", "ttft_p95", "queue_depth", "tokens_per_second", "startup_delay_p95", "rebuffer_ratio", "request_rate"];
const SETTLED = ["corrected", "not_needed", "confirmed"];
const byUrgency = (a: FindingRow, b: FindingRow) =>
  Number(b.status === "reopened") - Number(a.status === "reopened") || PRIORITIES.indexOf(a.priority) - PRIORITIES.indexOf(b.priority) || b.confidence - a.confidence;

/** The findings to look at first, each with its corrective measure. */
function TopFindings({ latest }: { latest: Latest }) {
  const scan = latest.scan.id;
  const { data } = useQuery({ queryKey: ["findings", "top", scan], queryFn: () => api.findings({ scan_id: scan, limit: 300 }) });
  const active = (data?.items ?? []).filter((f) => !SETTLED.includes(f.status)).sort(byUrgency);
  return (
    <Card title="Correct first" actions={<Link className={more} to={`/findings?scan=${scan}`}>All findings</Link>} flush>
      {active.length === 0 ? <p className="p-4 text-ink-2">{data ? "No active findings." : "Loading…"}</p> : (
        <ul className="divide-y divide-line">
          {active.slice(0, 5).map((f) => (
            <li key={f.id} className="px-4 py-2.5">
              <div className="flex items-start justify-between gap-3">
                <Link className={`font-medium ${link}`} to={`/findings?scan=${scan}&finding=${f.id}`}>{f.title}</Link>
                <span className="flex shrink-0 flex-wrap justify-end gap-1.5">{f.status === "reopened" && <FindingStatusBadge status={f.status} />}<PriorityBadge priority={f.priority} /></span>
              </div>
              <p className="mt-0.5 line-clamp-2 text-ink-2">{f.recommended_action}</p>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

function NodeSummary({ latest }: { latest: Latest }) {
  const scan = latest.scan.id;
  const metric = (n: Latest["nodes"][number], name: string) => n.metrics.find((m) => m.metric === name);
  return (
    <Card title="Nodes" note="Averages over the scan window" actions={<Link className={more} to={`/nodes?scan=${scan}`}>Statistics per node</Link>} flush>
      <Table caption="Nodes" rows={latest.nodes} rowKey={(n) => n.name} columns={[
        { header: "Node", cell: (n) => <Link className={`whitespace-nowrap font-mono text-xs font-semibold ${link}`} to={`/nodes?scan=${scan}&node=${encodeURIComponent(n.name)}`}>{n.name}</Link> },
        { header: "Status", cell: (n) => <NodeStatusBadge status={n.status} /> },
        { header: "CPU", cell: (n) => <UseCell metric={metric(n, "node_cpu_utilization")} label={`CPU use of ${n.name}`} /> },
        { header: "Memory", cell: (n) => <UseCell metric={metric(n, "node_memory_utilization")} label={`Memory use of ${n.name}`} /> },
      ]} />
    </Card>
  );
}

/** The newest finished scan of every environment, side by side. */
function EnvironmentsTable({ scans, onChoose }: { scans: Scan[]; onChoose: (id: string) => void }) {
  const newest = [...new Map([...scans].reverse().map((s) => [s.environment_id, s])).values()].sort((a, b) => a.environment_name.localeCompare(b.environment_name));
  if (newest.length < 2) return null;
  return (
    <Card title="Environments" note="Newest finished scan of each" flush>
      <Table caption="Environments" rows={newest} rowKey={(s) => s.environment_id} columns={[
        { header: "Environment", cell: (s) => <button type="button" className={`text-left font-medium ${link}`} onClick={() => { onChoose(s.environment_id); }}>{s.environment_name}</button> },
        { header: "Health", cell: (s) => (s.health ? <HealthBadge health={s.health} /> : "Unknown") },
        { header: "Critical and high", numeric: true, cell: (s) => (s.finding_counts.critical ?? 0) + (s.finding_counts.high ?? 0) },
        { header: "All findings", numeric: true, cell: (s) => <Link className={link} to={`/findings?scan=${s.id}`}>{totalFindings(s)}</Link> },
        { header: "Scanned", cell: (s) => <Link className={`whitespace-nowrap ${link}`} to={`/scans/${s.id}`} title={formatDate(s.created_at)}>{timeAgo(s.created_at)}</Link> },
      ]} />
    </Card>
  );
}

function LatestScan({ latest, connections }: { latest: Latest; connections: OverviewData["connections"] }) {
  const { scan, health, infrastructure } = latest;
  const kpis = KPI_ORDER.map((m) => latest.kpis.filter((k) => k.metric === m).sort((a, b) => b.recent - a.recent)[0]).filter((k) => k !== undefined);
  const colors = colorMap(latest.trends.filter((t) => TRENDS.some(([m]) => m === t.metric)).map((t) => t.component));
  const urgent = (latest.by_priority.critical ?? 0) + (latest.by_priority.high ?? 0);
  const ready = latest.nodes.filter((n) => n.status === "ready").length;
  const charts = TRENDS.map(([metric, title]) => ({ title, series: latest.trends.filter((t): t is SeriesItem => t.metric === metric) })).filter((c) => c.series.length > 0);
  return (
    <>
      {scan.fixture_data && <FixtureNote />}
      {latest.still_present.length > 0 && (
        <Note tone="critical">
          <strong className="font-semibold">{latest.still_present.length === 1 ? "A finding that was marked is still present: " : `${String(latest.still_present.length)} findings that were marked are still present: `}</strong>
          {latest.still_present.map((f, i) => <span key={f.id}>{i > 0 && "; "}<Link className="underline underline-offset-2" to={`/findings?scan=${scan.id}&finding=${f.id}`}>{f.title}</Link></span>)}
        </Note>
      )}
      <div className="grid items-stretch gap-4 xl:grid-cols-[2fr_1fr] [&>*]:min-w-0">
      <Card title="Operational health" actions={<Link className={more} to={`/reports?scan=${scan.id}`}>Open report</Link>} flush>
        <div className="px-4 py-3">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
          {health && <HealthBadge health={health.status} />}
          <p className="font-medium">{health?.reason}</p>
        </div>
        <p className="mt-1.5 text-xs text-ink-2">{scan.environment_name}, <Link className="underline underline-offset-2" to={`/scans/${scan.id}`}>scan {shortId(scan.id)}</Link>, {scan.params.time_range_minutes} minutes to {formatDate(scan.window_end)}</p>
        </div>
        <StatStrip>
        <Stat label="Active findings" value={latest.active_findings} detail={`${String(urgent)} critical or high`} />
        <Stat label="To verify" value={latest.awaiting_check} detail={latest.awaiting_check ? "Marked as corrected" : "Nothing marked"} />
        <Stat label="Workloads" value={infrastructure?.workloads ?? "Unknown"} />
        <Stat label="Nodes" value={infrastructure?.nodes ?? (latest.nodes.length || "Unknown")} {...(ready ? { detail: `${String(ready)} ready` } : {})} />
        <Stat label="Connections" value={connections.enabled} detail={connections.failing ? `${String(connections.failing)} failing` : "All working"} />
        </StatStrip>
      </Card>
      <Card title="Active findings by priority"><PriorityBars counts={latest.by_priority} /></Card>
      </div>
      <div className="grid items-start gap-4 xl:grid-cols-2 [&>*]:min-w-0">
        <TopFindings latest={latest} />
        {latest.nodes.length > 0 && <NodeSummary latest={latest} />}
      </div>
      {kpis.length > 0 && (
        <section aria-labelledby="kpis" className="overflow-hidden rounded-md border border-line">
          <h2 id="kpis" className="flex min-h-11 flex-wrap items-center gap-x-2.5 bg-surface px-4 font-semibold">Key measurements <span className="text-xs font-normal text-ink-2">Component with the highest value, recent average</span></h2>
          <div className="flex flex-wrap gap-px border-t border-line bg-line">{kpis.map((k) => <KpiTile key={k.ref} kpi={k} scanId={scan.id} />)}</div>
        </section>
      )}
      {charts.length > 0 && (
        <Card title="Use of limits by workload">
          <div className="grid gap-x-8 gap-y-6 lg:grid-cols-2">{charts.map((c) => <TimeSeriesChart key={c.title} title={c.title} series={c.series} colors={colors} />)}</div>
        </Card>
      )}
    </>
  );
}

export function Overview() {
  const filters = useFilters();
  const environment = filters.get("environment");
  const environments = useEnvironments();
  const { scans } = useReportScans();
  const { data, error, isPending, refetch } = useQuery({
    queryKey: ["overview", environment], queryFn: () => api.overview(environment || undefined), refetchInterval: 15000,
  });
  const choose = (v: string) => { filters.set({ environment: v }); };
  const header = (
    <PageHeader title="Overview" actions={
      <Select label="Environment" hideLabel value={environment} onValue={choose} options={[{ value: "", label: "All environments" }, ...(environments.data ?? []).map((e) => ({ value: e.id, label: e.name }))]} />
    }>{environment ? "The newest finished scan of this environment." : "The newest finished scan. Choose an environment to see only that one."}</PageHeader>
  );
  if (isPending) return <>{header}<Loading /></>;
  if (error) return <>{header}<ErrorNote error={error} retry={() => void refetch()} /></>;
  const { latest, connections, recent_scans } = data;
  if (!latest && recent_scans.length === 0) {
    return (
      <>{header}
        <Empty title={connections.total ? "Ready for a first scan" : "Connect an environment to begin"}
          action={<Link to={connections.total ? "/scan" : "/connections"} className={buttonClass("primary")}>{connections.total ? "Start a scan" : "Add a connection"}</Link>}>
          {connections.total ? "Your data sources are set up. A scan collects their data and reports what it finds." : "Add a Kubernetes cluster, Prometheus or a log source. You can also scan a blueprint file on its own."}
        </Empty>
      </>
    );
  }
  return (
    <>
      {header}
      <div className="space-y-4">
        {!environment && scans && <EnvironmentsTable scans={scans} onChoose={choose} />}
        {latest && <LatestScan latest={latest} connections={connections} />}
        <Card title="Recent scans" actions={<Link className={more} to="/scans">Scan history</Link>} flush>
          <Table caption="Recent scans" rows={recent_scans} rowKey={(s) => s.id} columns={[
            { header: "Scan", cell: (s) => <Link className="font-mono text-xs underline underline-offset-2" to={`/scans/${s.id}`}>{shortId(s.id)}</Link> },
            { header: "Environment", cell: (s) => s.environment_name },
            { header: "Started", cell: (s) => <span className="whitespace-nowrap" title={formatDate(s.created_at)}>{timeAgo(s.created_at)}</span> },
            { header: "Status", cell: (s) => <StatusBadge status={s.status} /> },
            { header: "Health", cell: (s) => (s.health ? <HealthBadge health={s.health} /> : "None") },
            { header: "Duration", numeric: true, cell: (s) => <span className="whitespace-nowrap">{formatDuration(s.duration_seconds)}</span> },
            { header: "Findings", numeric: true, cell: (s) => (s.has_report ? totalFindings(s) : "None") },
          ]} />
        </Card>
      </div>
    </>
  );
}
