import { useQuery } from "@tanstack/react-query";
import { useDeferredValue } from "react";
import { FindingCard } from "@/components/FindingCard";
import { Button, Card, Empty, ErrorNote, Field, findingStatusText, Loading, Note, PageHeader, Select } from "@/components/ui";
import { PRIORITIES, scanLabel, words } from "@/lib/format";
import { useEnvironments, useFilters, useMeta, useReportScans } from "@/lib/hooks";
import { api } from "@/services/api";
import type { FindingRow, FindingStatus } from "@/types/api";

const STATUSES: FindingStatus[] = ["open", "reopened", "acknowledged", "corrected", "not_needed", "confirmed"];
const all = (label: string) => ({ value: "", label });

export function Findings() {
  const { get, set } = useFilters();
  const scan = get("scan"), environment = get("environment"), category = get("category");
  const priority = get("priority"), confidence = get("confidence"), resource = get("resource"), status = get("status"), chosen = get("finding");
  const search = useDeferredValue(resource);
  const environments = useEnvironments();
  const meta = useMeta();
  const { scans } = useReportScans(environment || undefined);
  // Without a choice, show the newest scan: a mix of old and new findings would not describe the present.
  const scanId = scan === "all" ? "" : scan || scans?.[0]?.id;
  const { data, error, refetch } = useQuery({
    queryKey: ["findings", scanId, environment, category, priority, confidence, search, status], enabled: scanId !== undefined || scans !== undefined,
    queryFn: () => api.findings({ scan_id: scanId, environment_id: environment, category, priority, min_confidence: confidence, resource: search, status, limit: 300 }),
    placeholderData: (previous) => previous,
  });
  const groups = new Map<string, FindingRow[]>();
  for (const f of data?.items ?? []) groups.set(f.category, [...(groups.get(f.category) ?? []), f]);
  const filtered = Boolean(category || priority || confidence || resource || status);
  const clear = () => { set({ category: "", priority: "", confidence: "", resource: "", status: "" }); };
  const back = (data?.items ?? []).filter((f) => f.status === "reopened").length;
  return (
    <>
      <PageHeader title="Findings">What was observed, why it matters and how to correct it. Mark a finding as corrected, and the next scan checks it.</PageHeader>
      <div className="mb-4 grid grid-cols-2 gap-3 rounded-md border border-line bg-surface p-3 md:grid-cols-4 xl:grid-cols-7 [&>*]:min-w-0">
        <Select label="Environment" value={environment} onValue={(v) => { set({ environment: v, scan: "" }); }} options={[all("All environments"), ...(environments.data ?? []).map((e) => ({ value: e.id, label: e.name }))]} />
        <Select label="Scan" value={scan} onValue={(v) => { set({ scan: v }); }} options={[all("Latest scan"), { value: "all", label: "All scans" }, ...(scans ?? []).map((s) => ({ value: s.id, label: scanLabel(s) }))]} />
        <Select label="Category" value={category} onValue={(v) => { set({ category: v }); }} options={[all("All categories"), ...(meta.data?.categories ?? []).map((c) => ({ value: c, label: words(c) }))]} />
        <Select label="Priority" value={priority} onValue={(v) => { set({ priority: v }); }} options={[all("Any priority"), ...PRIORITIES.map((p) => ({ value: p, label: words(p) }))]} />
        <Select label="Status" value={status} onValue={(v) => { set({ status: v }); }} options={[all("Any status"), ...STATUSES.map((v) => ({ value: v, label: findingStatusText(v) }))]} />
        <Select label="Confidence" value={confidence} onValue={(v) => { set({ confidence: v }); }} options={[all("Any confidence"), { value: "0.5", label: "Medium or higher" }, { value: "0.8", label: "High only" }]} />
        <Field label="Resource">{(p) => <input {...p} type="search" placeholder="Name contains" value={resource} onChange={(e) => { set({ resource: e.target.value }); }} />}</Field>
      </div>
      {error ? <ErrorNote error={error} retry={() => void refetch()} /> : !data ? <Loading /> : (
        <>
          {back > 0 && <div className="mb-4"><Note tone="critical"><strong className="font-semibold">{back} {back === 1 ? "finding was" : "findings were"} marked, but {back === 1 ? "is" : "are"} still present.</strong> Open {back === 1 ? "it" : "them"} to see what this scan measured.</Note></div>}
          <p role="status" className="mb-3 text-sm text-ink-2">{data.total} {data.total === 1 ? "finding" : "findings"}{data.total > data.items.length && `, showing the first ${String(data.items.length)}`}{filtered && <> <Button kind="quiet" onClick={clear}>Clear filters</Button></>}</p>
          {data.items.length === 0 && <Empty title={filtered ? "No findings match these filters" : scans?.length ? "No findings in this scan" : "No findings yet"}>{filtered ? "Clear the filters to see the rest." : scans?.length ? "Check the report's data coverage to see what was and was not measured." : "Run a scan to see results here."}</Empty>}
          <div className="space-y-4">
            {[...groups].map(([name, items]) => (
              <Card key={name} title={words(name)} note={`${String(items.length)} ${items.length === 1 ? "finding" : "findings"}`} flush>
                {items.map((f) => <FindingCard key={f.id} finding={f} showScan={scan === "all"} startOpen={f.id === chosen} />)}
              </Card>
            ))}
          </div>
        </>
      )}
    </>
  );
}
