import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { Button, buttonClass, Card, ErrorNote, FixtureNote, HealthBadge, Loading, Note, PageHeader, StatusBadge } from "@/components/ui";
import { formatDate, formatDuration, isActive, shortId, totalFindings, words } from "@/lib/format";
import { useLiveScan } from "@/lib/hooks";
import { api } from "@/services/api";
import type { ScanTask } from "@/types/api";

const GROUPS = [["collect", "Data collection"], ["agent", "Agents"], ["report", "Report"]] as const;

function taskTime(t: ScanTask): string {
  if (!t.started_at || !t.finished_at) return "";
  return formatDuration((new Date(t.finished_at).getTime() - new Date(t.started_at).getTime()) / 1000);
}

export function ScanDetail() {
  const { id = "" } = useParams();
  const client = useQueryClient();
  const { data: scan, error, refetch } = useLiveScan(id);
  const cancel = useMutation({ mutationFn: () => api.cancelScan(id), onSettled: () => client.invalidateQueries({ queryKey: ["scan", id] }) });
  if (error) return <><PageHeader title="Scan" /><ErrorNote error={error} retry={() => void refetch()} /></>;
  if (!scan) return <Loading />;
  const active = isActive(scan.status);
  return (
    <>
      <PageHeader title={`Scan ${shortId(scan.id)}`} actions={
        <>
          {active && <Button busy={cancel.isPending || scan.cancel_requested} onClick={() => { cancel.mutate(); }}>{scan.cancel_requested ? "Cancelling" : "Cancel scan"}</Button>}
          {scan.has_report && <><Link className={buttonClass()} to={`/findings?scan=${scan.id}`}>Findings</Link><Link className={buttonClass("primary")} to={`/reports?scan=${scan.id}`}>Open report</Link></>}
        </>
      }>{scan.environment_name}, {scan.params.time_range_minutes} minutes to {formatDate(scan.window_end)}</PageHeader>
      <div className="space-y-4">
        {cancel.error && <ErrorNote error={cancel.error} />}
        <div aria-live="polite" className="flex flex-wrap items-center gap-x-6 gap-y-2">
          <StatusBadge status={scan.status} />
          {scan.health && <HealthBadge health={scan.health} />}
          <span className="text-sm text-ink-2">{scan.started_at ? `Duration ${formatDuration(scan.duration_seconds)}` : scan.status === "queued" ? "Waiting for a worker" : "Did not start"}</span>
          {scan.has_report && <span className="text-sm text-ink-2">{totalFindings(scan)} findings</span>}
        </div>
        {scan.error && <ErrorNote error={new Error(scan.error)} />}
        {scan.status === "partial" && <Note tone="warning">Some sources or agents had problems. The report covers what could be collected and lists the gaps.</Note>}
        {scan.fixture_data && <FixtureNote />}
        <div className="grid items-start gap-4 lg:grid-cols-[3fr_2fr]">
          <Card title="Supervisor tasks">
            {scan.tasks.length === 0 && <p className="text-sm text-ink-2">{active ? "Tasks appear here once the scan starts." : "No tasks ran."}</p>}
            <div className="space-y-5">
              {GROUPS.map(([kind, title]) => {
                const tasks = scan.tasks.filter((t) => t.kind === kind);
                return tasks.length > 0 && (
                  <div key={kind}>
                    <h3 className="mb-1 text-sm font-medium text-ink-2">{title}</h3>
                    <ul className="divide-y divide-line">
                      {tasks.map((t) => (
                        <li key={t.name} className="py-2.5">
                          <div className="flex items-center justify-between gap-3"><span className="font-medium">{kind === "collect" ? t.name : words(t.name)}</span><span className="flex items-center gap-3 text-xs text-ink-2"><span className="tabular-nums">{taskTime(t)}</span><StatusBadge status={t.status} /></span></div>
                          {t.message && <p className="mt-0.5 text-sm text-ink-2">{t.message}</p>}
                        </li>
                      ))}
                    </ul>
                  </div>
                );
              })}
            </div>
          </Card>
          <Card title="Progress">
            <ol className="space-y-3 text-sm">
              {scan.events.map((e) => (
                <li key={e.id} className="grid grid-cols-[4.5rem_1fr] gap-3">
                  <time className="tabular-nums text-ink-2" dateTime={e.created_at}>{new Date(e.created_at).toLocaleTimeString(undefined, { hour12: false })}</time>
                  <span className={e.level === "info" ? undefined : "font-medium"}>{e.message}</span>
                </li>
              ))}
            </ol>
          </Card>
        </div>
      </div>
    </>
  );
}
