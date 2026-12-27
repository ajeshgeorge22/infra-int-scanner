import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { buttonClass, Card, Empty, ErrorNote, Loading, PageHeader, Select, StatusBadge, Table } from "@/components/ui";
import { formatDate, formatDuration, isActive, shortId, totalFindings } from "@/lib/format";
import { useEnvironments, useFilters } from "@/lib/hooks";
import { api } from "@/services/api";
import type { ScanStatus } from "@/types/api";

const STATUSES: [ScanStatus, string][] = [["queued", "Queued"], ["running", "Running"], ["completed", "Completed"], ["partial", "Partly complete"], ["failed", "Failed"], ["cancelled", "Cancelled"]];
const PAGE = 25;

export function ScanHistory() {
  const filters = useFilters();
  const environment = filters.get("environment"), status = filters.get("status");
  const environments = useEnvironments();
  const [key = "created_at", order = "desc"] = (filters.get("sort") || "created_at.desc").split(".");
  const page = Number(filters.get("page")) || 0;
  const offset = page * PAGE;
  const { data, error, isPending, refetch } = useQuery({
    queryKey: ["scans", environment, status, key, order, offset],
    queryFn: () => api.scans({ environment_id: environment, status, sort: key, order, limit: PAGE, offset }),
    refetchInterval: (q) => (q.state.data?.items.some((s) => isActive(s.status)) ? 3000 : false),
  });
  return (
    <>
      <PageHeader title="Scan history" />
      <div className="mb-4 flex flex-wrap gap-3 rounded-md border border-line bg-surface p-3">
        <Select label="Environment" value={environment} onValue={(v) => { filters.set({ environment: v, page: "" }); }} options={[{ value: "", label: "All environments" }, ...(environments.data ?? []).map((e) => ({ value: e.id, label: e.name }))]} />
        <Select label="Status" value={status} onValue={(v) => { filters.set({ status: v, page: "" }); }} options={[{ value: "", label: "Any status" }, ...STATUSES.map(([value, label]) => ({ value, label }))]} />
      </div>
      {error ? <ErrorNote error={error} retry={() => void refetch()} /> : isPending ? <Loading /> : data.items.length === 0 ? (
        <Empty title={environment || status ? "No scans match these filters" : "No scans yet"}>{environment || status ? "Change or clear the filters to see more." : "Finished scans are listed here with their reports."}</Empty>
      ) : (
        <Card flush>
          <Table caption="Scans" rows={data.items} rowKey={(s) => s.id} sort={{ key, order }}
            onSort={(next) => { filters.set({ sort: `${next}.${next === key && order === "desc" ? "asc" : "desc"}`, page: "" }); }}
            columns={[
              { header: "Scan", cell: (s) => <Link className="font-mono underline underline-offset-2" to={`/scans/${s.id}`}>{shortId(s.id)}</Link> },
              { header: "Environment", cell: (s) => s.environment_name },
              { header: "Started", sort: "created_at", cell: (s) => <span className="whitespace-nowrap">{formatDate(s.created_at)}</span> },
              { header: "Duration", sort: "duration", numeric: true, cell: (s) => <span className="whitespace-nowrap">{formatDuration(s.duration_seconds)}</span> },
              { header: "Status", sort: "status", cell: (s) => <StatusBadge status={s.status} /> },
              { header: "Critical and high", numeric: true, cell: (s) => (s.has_report ? (s.finding_counts.critical ?? 0) + (s.finding_counts.high ?? 0) : "None") },
              { header: "All findings", numeric: true, cell: (s) => (s.has_report ? <Link className="underline underline-offset-2" to={`/findings?scan=${s.id}`}>{totalFindings(s)}</Link> : "None") },
              { header: "Report", cell: (s) => (s.has_report ? <Link className="underline underline-offset-2" to={`/reports?scan=${s.id}`}>Open</Link> : "Not available") },
            ]} />
          {data.total > PAGE && (
            <div className="flex items-center justify-between border-t border-line px-4 py-2 text-sm text-ink-2">
              <span>{offset + 1} to {Math.min(offset + PAGE, data.total)} of {data.total}</span>
              <span className="flex gap-2">
                <button type="button" className={buttonClass()} disabled={offset === 0} onClick={() => { filters.set({ page: page > 1 ? String(page - 1) : "" }); }}>Newer</button>
                <button type="button" className={buttonClass()} disabled={offset + PAGE >= data.total} onClick={() => { filters.set({ page: String(page + 1) }); }}>Older</button>
              </span>
            </div>
          )}
        </Card>
      )}
    </>
  );
}
