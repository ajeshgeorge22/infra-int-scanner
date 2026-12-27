import { useQuery } from "@tanstack/react-query";
import { Download, Printer } from "lucide-react";
import type { ReactNode } from "react";
import { colorMap, TimeSeriesChart } from "@/components/charts";
import { RemediationView } from "@/components/Remediation";
import { useSelectedScan } from "@/components/ScanPicker";
import { Badge, Button, buttonClass, ConfidenceText, ErrorNote, FindingStatusBadge, findingStatusText, FixtureNote, HealthBadge, Loading, NodeStatusBadge, PageHeader, PriorityBadge, StatusBadge, Table } from "@/components/ui";
import { formatDate, safeHref, words } from "@/lib/format";
import { api } from "@/services/api";
import type { Evidence, Report, SeriesItem } from "@/types/api";

const CHARTS: Record<string, [string, string][]> = {
  performance: [["latency_p95", "Latency p95"], ["error_ratio", "Error ratio"]],
  network: [["upstream_latency_p95", "Service-to-service latency p95"], ["network_transmit", "Egress throughput"]],
  capacity: [["cpu_saturation", "CPU use against limit"], ["memory_saturation", "Memory use against limit"], ["queue_depth", "Queue depth"]],
  workload: [["ttft_p95", "Time to first token p95"], ["tokens_per_second", "Generated tokens per second"], ["startup_delay_p95", "Playback startup delay p95"], ["rebuffer_ratio", "Rebuffering ratio"]],
};

const Section = ({ id, title, children }: { id: string; title: string; children: ReactNode }) => (
  <section aria-labelledby={id} className="border-t border-line pt-5"><h2 id={id} className="mb-3 text-base font-semibold">{title}</h2>{children}</section>
);
const Bullets = ({ items }: { items: string[] }) => <ul className="list-disc space-y-1 pl-5">{items.map((i) => <li key={i} className="break-words">{i}</li>)}</ul>;
const names = (items: string[]) => items.join(", ") || "None";
const Refs = ({ items }: { items: string[] }) => <span className="font-mono text-xs text-ink-2">{items.join(", ")}</span>;

export function ReportView({ report: r, evidence }: { report: Report; evidence: Evidence[] }) {
  const series = evidence.filter((e) => e.kind === "timeseries" && e.data.points).map((e): SeriesItem => ({
    metric: e.metric ?? "", component: e.resource.split("/").at(-1) ?? e.resource, title: e.title, unit: e.unit, ref: e.ref, points: e.data.points ?? [],
  }));
  const colors = colorMap(series.map((s) => s.component));
  const { infrastructure_overview: overview, observed_architecture: architecture, blueprint_comparison: comparison, data_coverage: coverage } = r;
  const usage = r.llm_usage;
  return (
    <article className="space-y-7 rounded-md border border-line bg-surface p-6 sm:p-8 print:border-0 print:p-0">
      <header>
        <h2 className="text-xl font-semibold">{r.scan.environment}</h2>
        <p className="mt-1 text-sm text-ink-2">{formatDate(r.scan.window_start)} to {formatDate(r.scan.window_end)}. Generated {formatDate(r.generated_at)}.</p>
        <p className="mt-3 flex flex-wrap items-center gap-3"><HealthBadge health={r.health.status} />{r.health.reason}</p>
        {r.scan.fixture_data && <div className="mt-4"><FixtureNote /></div>}
      </header>
      <Section id="summary" title="Executive summary">
        <p className="max-w-3xl">{r.executive_summary}</p>
        {r.key_risks.length > 0 && <div className="mt-4"><h3 className="mb-1 font-medium">Key risks</h3><Bullets items={r.key_risks} /></div>}
      </Section>
      {r.follow_up && r.follow_up.length > 0 && (
        <Section id="follow-up" title="Findings that were marked">
          <Table caption="Follow-up" rows={r.follow_up} rowKey={(f) => f.fingerprint} columns={[
            { header: "Finding", cell: (f) => <>{f.title}{f.note && <span className="block text-xs text-ink-2">Note: {f.note}</span>}</> }, { header: "Marked as", cell: (f) => <span className="whitespace-nowrap">{findingStatusText(f.marked_as).split(",")[0]}</span> },
            { header: "Now", cell: (f) => <FindingStatusBadge status={f.status} /> }, { header: "What this scan saw", cell: (f) => f.message }, { header: "Finding number", cell: (f) => f.finding ?? "None" },
          ]} />
        </Section>
      )}
      <Section id="overview" title="Infrastructure overview">
        <dl className="flex flex-wrap gap-x-10 gap-y-3">{(["workloads", "services", "nodes"] as const).map((k) => <div key={k}><dt className="text-sm text-ink-2">{words(k)}</dt><dd className="text-xl font-semibold">{overview[k] ?? "Not collected"}</dd></div>)}</dl>
        {overview.dashboards.length > 0 && <p className="mt-4 text-sm">Dashboards: {overview.dashboards.map((d, i) => { const href = safeHref(d.url); return <span key={d.url}>{i > 0 && ", "}{href ? <a className="underline underline-offset-2" href={href} target="_blank" rel="noreferrer">{d.title}</a> : d.title}</span>; })}</p>}
      </Section>
      <Section id="architecture" title="Observed architecture">
        {architecture.workloads.length > 0 ? (
          <Table caption="Observed workloads" rows={architecture.workloads} rowKey={(w) => `${w.namespace}/${w.name}`} columns={[
            { header: "Workload", cell: (w) => w.name }, { header: "Kind", cell: (w) => w.kind }, { header: "Namespace", cell: (w) => w.namespace },
            { header: "Ready", numeric: true, cell: (w) => `${String(w.ready)} of ${String(w.desired)}` }, { header: "Restarts", numeric: true, cell: (w) => w.restarts }, { header: "Evidence", cell: (w) => <Refs items={[w.ref]} /> },
          ]} />
        ) : <p className="text-sm">Components seen in telemetry: {names(architecture.components)}.</p>}
        {architecture.relationships.length > 0 && <div className="mt-5"><Table caption="Relationships" rows={architecture.relationships} rowKey={(e) => `${e.source}|${e.target}|${e.nature}`} columns={[
          { header: "From", cell: (e) => e.source }, { header: "To", cell: (e) => e.target }, { header: "Basis", cell: (e) => words(e.nature) }, { header: "Evidence", cell: (e) => <Refs items={e.evidence_refs} /> },
        ]} /></div>}
      </Section>
      {r.nodes && r.nodes.length > 0 && (
        <Section id="nodes" title="Statistics per node">
          <Table caption="Statistics per node" rows={r.nodes.flatMap((n) => n.metrics.map((m) => ({ n, m })))} rowKey={({ m }) => m.ref} columns={[
            { header: "Node", cell: ({ n }) => <span className="whitespace-nowrap font-mono text-xs">{n.name}</span> }, { header: "Status", cell: ({ n }) => <NodeStatusBadge status={n.status} /> }, { header: "Measurement", cell: ({ m }) => m.title },
            { header: "Average", numeric: true, cell: ({ m }) => m.stats.text.avg }, { header: "95th percentile", numeric: true, cell: ({ m }) => m.stats.text.p95 }, { header: "Peak", numeric: true, cell: ({ m }) => m.stats.text.max }, { header: "Evidence", cell: ({ m }) => <Refs items={[m.ref]} /> },
          ]} />
          {r.nodes.some((n) => n.advice.length > 0) && <div className="mt-4 text-sm"><h3 className="mb-1 font-medium">Optimization</h3><Bullets items={r.nodes.flatMap((n) => n.advice.map((a) => `${n.name}: ${a.text}`))} /></div>}
        </Section>
      )}
      <Section id="comparison" title="Blueprint comparison">
        {comparison.available ? (
          <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-[14rem_1fr]">
            <dt className="text-ink-2">Files</dt><dd>{names(comparison.documents)}</dd><dt className="text-ink-2">Declared and observed</dt><dd>{names(comparison.matched)}</dd>
            <dt className="text-ink-2">Declared, not observed</dt><dd>{names(comparison.declared_not_observed)}</dd><dt className="text-ink-2">Observed, not declared</dt><dd>{names(comparison.observed_not_declared)}</dd>
            <dt className="text-ink-2">Differences reported in</dt><dd>{names(comparison.drift_findings)}</dd>
          </dl>
        ) : <p className="text-sm">No blueprint was selected for this scan.</p>}
      </Section>
      {r.sections.map((s) => {
        const charts = (CHARTS[s.key] ?? []).map(([metric, title]) => ({ metric, title, items: series.filter((x) => x.metric === metric) })).filter((c) => c.items.length);
        return (
          <Section key={s.key} id={s.key} title={s.title}>
            <p>{s.summary}{s.findings.length > 0 && ` See ${s.findings.join(", ")}.`}</p>
            {charts.length > 0 && <div className="mt-5 grid gap-8 md:grid-cols-2">{charts.map((c) => <TimeSeriesChart key={c.metric} title={c.title} series={c.items} colors={colors} />)}</div>}
            {s.measurements.length > 0 && <div className="mt-5"><Table caption={`${s.title} measurements`} rows={s.measurements} rowKey={(m) => m.ref} columns={[
              { header: "Measurement", cell: (m) => m.title }, { header: "Recent average", numeric: true, cell: (m) => m.recent_text }, { header: "Peak", numeric: true, cell: (m) => m.max_text }, { header: "Evidence", cell: (m) => <Refs items={[m.ref]} /> },
            ]} /></div>}
          </Section>
        );
      })}
      <Section id="findings" title="Findings">
        {r.findings.length === 0 && <p>No findings were raised from the data that was collected.</p>}
        <div className="space-y-7">
          {r.findings.map((f, i) => (
            <div key={f.fingerprint} className="avoid-break">
              <h3 className="flex flex-wrap items-center gap-2 font-medium"><span className="text-ink-2">F-{String(i + 1).padStart(3, "0")}</span>{f.title}<PriorityBadge priority={f.priority} /></h3>
              <p className="mt-0.5 text-xs text-ink-2">{words(f.category)}, <span className="font-mono">{f.resource}</span>, <ConfidenceText value={f.confidence} />, {formatDate(f.observed_from)} to {formatDate(f.observed_to)}</p>
              <div className="mt-2 max-w-3xl space-y-2 text-sm">
                <p>{f.description}</p>{f.facts.length > 0 && <Bullets items={f.facts} />}
                <p><strong className="font-medium">Why it matters.</strong> {f.impact}</p>
                {f.inferences.length > 0 && <p><strong className="font-medium">Inferred, not measured.</strong> {f.inferences.join(" ")}</p>}
                {f.limitations.length > 0 && <p className="text-ink-2"><strong className="font-medium">Limitations.</strong> {f.limitations.join(" ")}</p>}
                <p>Evidence: <Refs items={f.evidence_refs} /></p>
                <RemediationView action={f.recommended_action} remediation={f.remediation} />
              </div>
            </div>
          ))}
        </div>
      </Section>
      {(r.correlations.length > 0 || r.hypotheses.length > 0) && (
        <Section id="relations" title="Possible relationships">
          <p className="mb-3 text-sm text-ink-2">These are inferences. Check them before acting on them.</p>
          <ul className="space-y-3 text-sm">{[...r.correlations, ...r.hypotheses].map((c) => <li key={c.statement}>{c.statement} <Refs items={c.evidence_refs} /></li>)}</ul>
        </Section>
      )}
      {r.conflicts.length > 0 && <Section id="conflicts" title="Conflicting observations"><ul className="space-y-2 text-sm">{r.conflicts.map((c) => <li key={c.statement}>{c.statement} <Refs items={c.evidence_refs} /></li>)}</ul></Section>}
      <Section id="recommendations" title="Prioritized recommendations">
        {r.recommendations.length ? <Table caption="Recommendations" rows={r.recommendations} rowKey={(x) => x.title} columns={[
          { header: "Priority", cell: (x) => <PriorityBadge priority={x.priority} /> }, { header: "Action", cell: (x) => <><p>{x.action}</p><p className="mt-0.5 text-xs text-ink-2">{x.rationale}</p></> },
          { header: "Resources", cell: (x) => x.resources.join(", ") }, { header: "Findings", cell: (x) => <Refs items={x.findings} /> },
        ]} /> : <p>None.</p>}
      </Section>
      <Section id="coverage" title="Data coverage">
        {coverage.sources.length > 0 ? <Table caption="Data sources" rows={coverage.sources} rowKey={(s) => s.name} columns={[
          { header: "Source", cell: (s) => <>{s.name} {s.fixture && <Badge tone="warning">Fixture</Badge>}</> }, { header: "Type", cell: (s) => words(s.kind) }, { header: "Status", cell: (s) => <StatusBadge status={s.status} /> }, { header: "Evidence", numeric: true, cell: (s) => s.evidence_count }, { header: "Notes", cell: (s) => s.message },
        ]} /> : <p className="text-sm">No live source was connected.</p>}
        {coverage.missing.length > 0 && <div className="mt-4 text-sm"><h3 className="mb-1 font-medium">Missing data</h3><Bullets items={coverage.missing} /></div>}
        {coverage.issues.length > 0 && <div className="mt-4 text-sm"><h3 className="mb-1 font-medium">Collection problems</h3><Bullets items={coverage.issues.map((i) => `${i.source}: ${i.message}`)} /></div>}
      </Section>
      <Section id="evidence" title="Evidence references">
        <Table caption="Cited evidence" rows={r.evidence.filter((e) => e.cited)} rowKey={(e) => e.ref} columns={[
          { header: "Ref", cell: (e) => <Refs items={[e.ref]} /> }, { header: "Evidence", cell: (e) => <>{e.title}<span className="block break-all font-mono text-xs text-ink-2">{e.query ?? e.location}</span></> },
          { header: "Basis", cell: (e) => words(e.nature) }, { header: "Source", cell: (e) => e.connection ?? words(e.source) }, { header: "Observed", cell: (e) => <span className="whitespace-nowrap">{formatDate(e.observed_at)}</span> },
        ]} />
      </Section>
      <Section id="limitations" title="Limitations"><div className="text-sm"><Bullets items={r.limitations} /></div></Section>
      <footer className="border-t border-line pt-4 text-xs text-ink-2">
        Narrative: {r.narrative_source}. Model: {usage.provider}/{usage.model}, {usage.calls} calls, {usage.input_tokens} input and {usage.output_tokens} output tokens, estimated cost {usage.cost_usd === null ? "unknown" : `$${usage.cost_usd.toFixed(4)}`}.
      </footer>
    </article>
  );
}

export function Reports() {
  const { id, gate, picker } = useSelectedScan();
  const report = useQuery({ queryKey: ["report", id], queryFn: () => api.report(id ?? ""), enabled: Boolean(id), staleTime: Infinity });
  const evidence = useQuery({ queryKey: ["evidence", id, "all"], queryFn: () => api.evidence(id ?? "", { limit: 500 }), enabled: Boolean(id), staleTime: Infinity });
  const error = report.error ?? evidence.error;
  return (
    <>
      <div className="print:hidden">
        <PageHeader title="Report" actions={id && (
          <>{picker}
            <a className={buttonClass()} href={api.reportUrl(id, "markdown")} download><Download aria-hidden className="size-4" />Markdown</a>
            <a className={buttonClass()} href={api.reportUrl(id, "json")} download><Download aria-hidden className="size-4" />JSON</a>
            <Button onClick={() => { window.print(); }}><Printer aria-hidden className="size-4" />Print</Button>
          </>
        )} />
      </div>
      {gate ?? (error ? <ErrorNote error={error} retry={() => { void report.refetch(); void evidence.refetch(); }} /> : report.data && evidence.data ? <ReportView report={report.data} evidence={evidence.data.items} /> : <Loading label="Loading report" />)}
    </>
  );
}
