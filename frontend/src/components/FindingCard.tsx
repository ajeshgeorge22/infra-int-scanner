import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ChevronRight } from "lucide-react";
import { type ReactNode, useState } from "react";
import { colorMap, TimeSeriesChart } from "@/components/charts";
import { RemediationView } from "@/components/Remediation";
import { Badge, Button, ConfidenceText, Dialog, ErrorNote, Field, findingStatusText, FindingStatusBadge, Loading, Note, PriorityBadge } from "@/components/ui";
import { formatDate, formatValue, words } from "@/lib/format";
import { api } from "@/services/api";
import type { Evidence, FindingChoice, FindingRow } from "@/types/api";

export function EvidenceItem({ item }: { item: Evidence }) {
  const { provenance: source, data } = item;
  const templates = (data.templates as { template: string; count: number; sample: string }[] | undefined) ?? [];
  return (
    <li className="rounded-md border border-line bg-surface p-4">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <span className="font-mono text-xs">{item.ref}</span>
        <strong className="font-medium">{item.title}</strong>
        <Badge>{words(item.nature)}</Badge>
        {source.fixture && <Badge tone="warning">Fixture</Badge>}
        {item.value !== null && <span className="ml-auto tabular-nums">{formatValue(item.value, item.unit)}</span>}
      </div>
      {data.points && data.points.length > 1 && (
        <div className="mt-3">
          <TimeSeriesChart title="Over the scan window" colors={colorMap([item.resource])}
            series={[{ metric: item.metric ?? "", component: item.resource, title: item.title, unit: item.unit, ref: item.ref, points: data.points }]} />
        </div>
      )}
      {templates.length > 0 && (
        <ul className="mt-3 space-y-1 text-xs">
          {templates.slice(0, 4).map((t) => <li key={t.template} className="flex gap-3"><span className="w-12 shrink-0 text-right tabular-nums text-ink-2">{t.count} ×</span><code className="min-w-0 break-words font-mono">{t.sample}</code></li>)}
        </ul>
      )}
      <dl className="mt-3 grid gap-x-4 gap-y-1 text-xs text-ink-2 sm:grid-cols-[auto_1fr]">
        <dt>Source</dt><dd>{source.connection_name ?? words(source.source)}</dd>
        <dt>Observed</dt><dd>{formatDate(item.observed_at)}</dd>
        {(source.query ?? source.location) && <><dt>{source.query ? "Query" : "Location"}</dt><dd className="min-w-0 break-words font-mono">{source.query ?? source.location}</dd></>}
        {source.assumptions.length > 0 && <><dt>Assumptions</dt><dd>{source.assumptions.join(" ")}</dd></>}
      </dl>
    </li>
  );
}

function EvidenceList({ scanId, refs }: { scanId: string; refs: string[] }) {
  const { data, error, isPending, refetch } = useQuery({
    queryKey: ["evidence", scanId, refs], queryFn: () => api.evidence(scanId, { ref: refs }), staleTime: Infinity,
  });
  if (isPending) return <Loading label="Loading evidence" />;
  if (error) return <ErrorNote error={error} retry={() => void refetch()} />;
  return <ul className="grid items-start gap-3 xl:grid-cols-2">{data.items.map((e) => <EvidenceItem key={e.ref} item={e} />)}</ul>;
}

const Part = ({ title, children }: { title: string; children: ReactNode }) => (
  <div><h4 className="text-sm font-medium">{title}</h4><div className="mt-1 text-sm text-ink-2">{children}</div></div>
);

const List = ({ items }: { items: string[] }) => <ul className="list-disc space-y-0.5 pl-5">{items.map((i) => <li key={i} className="break-words">{i}</li>)}</ul>;

const MARKS = {
  corrected: ["Mark as corrected", "The next scan checks this. If the problem is still there, it is reported again as still present. Scan a time range that starts after your change, so that older data does not count."],
  not_needed: ["Mark as not needed", "Later scans keep this out of the active findings. You are told if it becomes more urgent."],
} as const;

function MarkDialog({ status, busy, error, onSave, onClose }: {
  status: keyof typeof MARKS; busy: boolean; error: unknown; onSave: (note: string) => void; onClose: () => void;
}) {
  const [note, setNote] = useState("");
  const [title, text] = MARKS[status];
  return (
    <Dialog title={title} onClose={onClose}>
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); onSave(note); }}>
        <p className="text-sm text-ink-2">{text}</p>
        <Field label="Note (optional)" hint="What was changed, or why it is not needed. It appears in the next report.">
          {(p) => <textarea {...p} rows={3} maxLength={500} value={note} onChange={(e) => { setNote(e.target.value); }} />}
        </Field>
        {error !== null && <ErrorNote error={error} />}
        <div className="flex justify-end gap-2"><Button kind="quiet" onClick={onClose}>Cancel</Button><Button type="submit" kind="primary" busy={busy}>{title}</Button></div>
      </form>
    </Dialog>
  );
}

function MarkNote({ finding: f }: { finding: FindingRow }) {
  if (!f.mark) return null;
  const { marked_as, marked_at, note, scan_id: checkedBy } = f.mark;
  // On the finding of an older scan, "this scan" would name the wrong one.
  const message = checkedBy && checkedBy !== f.scan_id ? f.mark.message?.replace("This scan", "A later scan").replace("this scan", "a later scan") : f.mark.message;
  const tone = f.status === "reopened" ? "critical" : f.status === "confirmed" ? "good" : "neutral";
  return (
    <Note tone={tone}>
      <p>{message ?? `Marked as ${findingStatusText(marked_as).toLowerCase().replace(", not checked yet", "")} on ${formatDate(marked_at)}.${marked_as === "corrected" ? " The next scan checks it." : ""}`}</p>
      {note && <p className="mt-0.5 text-ink-2">Your note: {note}</p>}
    </Note>
  );
}

export function FindingCard({ finding: f, showScan, startOpen = false }: { finding: FindingRow; showScan?: boolean; startOpen?: boolean }) {
  const [open, setOpen] = useState(startOpen);
  const [marking, setMarking] = useState<keyof typeof MARKS | null>(null);
  const client = useQueryClient();
  const update = useMutation({
    mutationFn: ({ status, note }: { status: FindingChoice; note?: string }) => api.updateFinding(f.id, status, note),
    onSuccess: async () => {
      setMarking(null);
      await Promise.all(["findings", "overview", "nodes"].map((key) => client.invalidateQueries({ queryKey: [key] })));
    },
  });
  const settled = f.status === "corrected" || f.status === "not_needed" || f.status === "confirmed";
  return (
    <article className="border-b border-line last:border-0">
      <h3>
        <button type="button" aria-expanded={open} onClick={() => { setOpen(!open); }} className="flex w-full items-start gap-3 px-4 py-2.5 text-left outline-offset-[-2px] hover:bg-sunken">
          <ChevronRight aria-hidden className={`mt-0.5 size-4 shrink-0 text-ink-2 transition-transform ${open ? "rotate-90" : ""}`} />
          <span className="min-w-0 flex-1">
            <span className={`block font-medium ${settled ? "text-ink-2" : ""}`}>{f.title}</span>
            <span className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs font-normal text-ink-2">
              <span>{f.number}</span><span className="break-all font-mono">{f.resource}</span>
              <ConfidenceText value={f.confidence} />
              {showScan && <span>{f.environment_name}, {formatDate(f.created_at)}</span>}
            </span>
          </span>
          <span className="flex flex-wrap justify-end gap-1.5">
            {f.status !== "open" && <FindingStatusBadge status={f.status} />}
            <PriorityBadge priority={f.priority} />
          </span>
        </button>
      </h3>
      {open && (
        <div className="space-y-5 border-t border-line bg-page px-4 py-5 sm:pl-11">
          <MarkNote finding={f} />
          <div className="grid items-start gap-6 xl:grid-cols-2">
            <div className="space-y-4">
              <Part title="What was observed"><p className="mb-1">{f.description}</p><List items={f.facts} /></Part>
              <Part title="Why it matters">{f.impact}</Part>
              {f.inferences.length > 0 && <Part title="Inferred, not measured"><List items={f.inferences} /></Part>}
              <Part title="When">{formatDate(f.observed_from)} to {formatDate(f.observed_to)}</Part>
              {f.limitations.length > 0 && <Part title="Limitations"><List items={f.limitations} /></Part>}
              <Part title="Found by">{f.contributing_agents.map(words).join(", ")}</Part>
            </div>
            <RemediationView action={f.recommended_action} remediation={f.remediation} />
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {settled || f.status === "acknowledged" ? null : <Button busy={update.isPending} onClick={() => { update.mutate({ status: "acknowledged" }); }}>Acknowledge</Button>}
            {!settled && (
              <>
                <Button kind="primary" onClick={() => { update.reset(); setMarking("corrected"); }}>Mark as corrected</Button>
                <Button onClick={() => { update.reset(); setMarking("not_needed"); }}>Mark as not needed</Button>
              </>
            )}
            {f.status !== "open" && f.status !== "reopened" && <Button busy={update.isPending} onClick={() => { update.mutate({ status: "open" }); }}>Reopen</Button>}
          </div>
          {update.error && !marking && <ErrorNote error={update.error} />}
          <div><h4 className="mb-2 text-sm font-medium">Supporting evidence</h4><EvidenceList scanId={f.scan_id} refs={f.evidence_refs} /></div>
        </div>
      )}
      {marking && <MarkDialog status={marking} busy={update.isPending} error={update.error} onClose={() => { setMarking(null); }} onSave={(note) => { update.mutate({ status: marking, note }); }} />}
    </article>
  );
}
