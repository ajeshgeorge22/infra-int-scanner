import {
  AlertOctagon, AlertTriangle, ArrowDown, BadgeCheck, CheckCircle2, CircleAlert, CircleDashed, CircleSlash, Eye, Info, Loader2,
  type LucideIcon, RotateCcw, Wrench, XCircle,
} from "lucide-react";
import { type ButtonHTMLAttributes, type ReactNode, type SelectHTMLAttributes, useEffect, useId, useRef } from "react";
import { confidenceLabel, words } from "@/lib/format";
import type { FindingStatus, Health, NodeStatus, Priority } from "@/types/api";

const cx = (...parts: (string | false | undefined)[]) => parts.filter(Boolean).join(" ");

export function PageHeader({ title, children, actions }: { title: string; children?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="mb-5 flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
      <div className="max-w-3xl">
        <h1 className="text-xl font-semibold tracking-tight">{title}</h1>
        {children && <p className="mt-0.5 text-ink-2">{children}</p>}
      </div>
      {actions && <div className="no-print flex flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}

/** A panel. With `flush`, tables and lists run to its edges. */
export function Card({ title, note, actions, children, className, flush }: {
  title?: string; note?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string; flush?: boolean;
}) {
  const id = useId();
  return (
    <section aria-labelledby={title ? id : undefined} className={cx("min-w-0 rounded-md border border-line bg-surface", className)}>
      {title && (
        <div className="flex min-h-11 flex-wrap items-center justify-between gap-x-4 gap-y-1 border-b border-line px-4 py-1.5">
          <div className="flex flex-wrap items-baseline gap-x-2.5"><h2 id={id} className="font-semibold">{title}</h2>{note && <span className="text-xs text-ink-2">{note}</span>}</div>
          {actions}
        </div>
      )}
      <div className={flush ? undefined : "p-4"}>{children}</div>
    </section>
  );
}

/** One row of figures inside a panel, separated by lines. */
export const StatStrip = ({ children }: { children: ReactNode }) => (
  <dl className="flex flex-wrap gap-px overflow-hidden rounded-b-md border-t border-line bg-line">{children}</dl>
);
export function Stat({ label, value, detail }: { label: string; value: ReactNode; detail?: ReactNode }) {
  return (
    <div className="flex flex-1 basis-32 flex-col bg-surface px-4 py-3">
      <dt className="text-xs text-ink-2">{label}</dt>
      <dd className="mt-0.5 text-xl font-semibold tabular-nums">{value}</dd>
      {detail && <dd className="text-xs text-ink-2">{detail}</dd>}
    </div>
  );
}

/** Share of a limit. Past the threshold the bar changes color and an icon with words says so. */
export function Meter({ value, text, label, threshold }: { value: number; text: string; label: string; threshold?: number | null }) {
  const over = threshold !== null && threshold !== undefined && value >= threshold;
  const share = Math.min(Math.max(value, 0), 1) * 100;
  return (
    <div className="min-w-20">
      <div className="flex items-center justify-between gap-2 text-xs tabular-nums">
        <span>{text}</span>
        {over && <span className="flex items-center gap-1 whitespace-nowrap"><AlertTriangle aria-hidden className="size-3" style={{ color: "color-mix(in oklab, var(--serious) 72%, var(--ink))" }} />High</span>}
      </div>
      <div role="meter" aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(share)} aria-valuetext={text} className="relative mt-1 h-1.5 rounded-sm bg-sunken">
        <div className="h-full rounded-sm" style={{ width: `${String(share)}%`, background: over ? "var(--serious)" : "var(--accent)" }} />
        {threshold && <span aria-hidden className="absolute -top-0.5 h-2.5 w-px bg-line-strong" style={{ left: `${String(threshold * 100)}%` }} />}
      </div>
    </div>
  );
}

const BUTTONS = {
  primary: "bg-accent text-accent-ink hover:opacity-90",
  secondary: "border border-line bg-surface shadow-[0_1px_0_var(--line)] hover:border-line-strong hover:bg-sunken",
  quiet: "text-ink-2 hover:bg-sunken hover:text-ink",
  danger: "border border-[var(--critical)] bg-surface hover:bg-[var(--critical-soft)]",
};
export const buttonClass = (kind: keyof typeof BUTTONS = "secondary") =>
  cx("inline-flex min-h-8 items-center justify-center gap-1.5 rounded px-3 py-1 text-sm font-medium transition-colors disabled:opacity-50", BUTTONS[kind]);

export function Button({ kind = "secondary", busy, children, className, disabled, ...rest }: ButtonHTMLAttributes<HTMLButtonElement> & {
  kind?: keyof typeof BUTTONS; busy?: boolean;
}) {
  return (
    <button type="button" className={cx(buttonClass(kind), className)} disabled={disabled || busy} {...rest}>
      {busy && <Loader2 aria-hidden className="size-4 animate-spin" />}
      {children}
    </button>
  );
}

const CONTROL = "w-full min-h-8 rounded border border-line-strong bg-surface px-2.5 py-1 text-sm disabled:opacity-60";

export function Field({ label, hint, children }: { label: string; hint?: ReactNode; children: (props: { id: string; "aria-describedby"?: string; className: string }) => ReactNode }) {
  const id = useId();
  const hintId = `${id}-hint`;
  return (
    <div>
      <label htmlFor={id} className="mb-1 block text-xs font-medium text-ink-2">{label}</label>
      {children({ id, "aria-describedby": hint ? hintId : undefined, className: CONTROL })}
      {hint && <p id={hintId} className="mt-1 text-xs text-ink-2">{hint}</p>}
    </div>
  );
}

export function Select({ label, options, value, onValue, hideLabel, ...rest }: Omit<SelectHTMLAttributes<HTMLSelectElement>, "onChange"> & {
  label: string; options: { value: string; label: string }[]; value: string; onValue: (value: string) => void; hideLabel?: boolean;
}) {
  const id = useId();
  return (
    <div className="min-w-36 max-w-full">
      <label htmlFor={id} className={hideLabel ? "sr-only" : "mb-1 block text-xs font-medium text-ink-2"}>{label}</label>
      <select id={id} className={CONTROL} value={value} onChange={(e) => { onValue(e.target.value); }} {...rest}>
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </div>
  );
}

const TONES = { good: "--good", warning: "--warning", serious: "--serious", critical: "--critical", neutral: "" } as const;
export type Tone = keyof typeof TONES;

/** Status is always icon plus words; color only reinforces it. */
export function Badge({ tone = "neutral", icon: Icon, children }: { tone?: Tone; icon?: LucideIcon; children: ReactNode }) {
  const color = TONES[tone];
  return (
    <span
      className="inline-flex items-center gap-1.5 whitespace-nowrap rounded px-2 py-0.5 text-xs font-medium"
      style={{ background: color ? `var(${color}-soft)` : "var(--sunken)" }}
    >
      {Icon && <Icon aria-hidden className="size-3.5" style={color ? { color: `color-mix(in oklab, var(${color}) 72%, var(--ink))` } : undefined} />}
      {children}
    </span>
  );
}

const PRIORITY: Record<Priority, [Tone, LucideIcon]> = {
  critical: ["critical", AlertOctagon], high: ["serious", AlertTriangle], medium: ["warning", CircleAlert],
  low: ["neutral", ArrowDown], informational: ["neutral", Info],
};
export function PriorityBadge({ priority }: { priority: Priority }) {
  const [tone, icon] = PRIORITY[priority];
  return <Badge tone={tone} icon={icon}>{words(priority)}</Badge>;
}

const STATUS: Record<string, [Tone, LucideIcon, string?]> = {
  queued: ["neutral", CircleDashed], pending: ["neutral", CircleDashed], running: ["neutral", Loader2],
  completed: ["good", CheckCircle2], succeeded: ["good", CheckCircle2], partial: ["warning", CircleAlert, "Partly complete"],
  failed: ["critical", XCircle], cancelled: ["neutral", CircleSlash], skipped: ["neutral", CircleSlash],
};
export function StatusBadge({ status }: { status: string }) {
  const [tone, icon, label] = STATUS[status] ?? ["neutral", Info];
  return <Badge tone={tone} icon={icon}>{label ?? words(status)}</Badge>;
}

const HEALTH: Record<Health, [Tone, LucideIcon]> = {
  healthy: ["good", CheckCircle2], at_risk: ["warning", CircleAlert], degraded: ["serious", AlertTriangle],
  critical: ["critical", AlertOctagon], unknown: ["neutral", CircleDashed],
};
export function HealthBadge({ health }: { health: Health }) {
  const [tone, icon] = HEALTH[health];
  return <Badge tone={tone} icon={icon}>{words(health)}</Badge>;
}

const FINDING_STATUS: Record<FindingStatus, [Tone, LucideIcon, string]> = {
  open: ["neutral", CircleDashed, "Open"], acknowledged: ["neutral", Eye, "Acknowledged"], corrected: ["neutral", Wrench, "Corrected, not checked yet"],
  not_needed: ["neutral", CircleSlash, "Not needed"], confirmed: ["good", BadgeCheck, "Correction confirmed"], reopened: ["critical", RotateCcw, "Still present"],
};
export const findingStatusText = (status: FindingStatus) => FINDING_STATUS[status][2];
export function FindingStatusBadge({ status }: { status: FindingStatus }) {
  const [tone, icon, label] = FINDING_STATUS[status];
  return <Badge tone={tone} icon={icon}>{label}</Badge>;
}

const NODE_STATUS: Record<NodeStatus, [Tone, LucideIcon, string]> = {
  ready: ["good", CheckCircle2, "Ready"], not_ready: ["critical", XCircle, "Not ready"], unknown: ["neutral", CircleDashed, "Unknown"],
};
export function NodeStatusBadge({ status }: { status: NodeStatus }) {
  const [tone, icon, label] = NODE_STATUS[status];
  return <Badge tone={tone} icon={icon}>{label}</Badge>;
}

export const ConfidenceText = ({ value }: { value: number }) => (
  <span title="How directly the evidence supports this finding">{confidenceLabel(value)} confidence ({Math.round(value * 100)}%)</span>
);

export function Loading({ label = "Loading" }: { label?: string }) {
  return (
    <div role="status" className="flex items-center gap-2 py-10 text-ink-2">
      <Loader2 aria-hidden className="size-4 animate-spin" /> {label}…
    </div>
  );
}

export function ErrorNote({ error, retry }: { error: unknown; retry?: () => void }) {
  return (
    <div role="alert" className="flex flex-wrap items-center gap-3 rounded-md border border-[var(--critical)] bg-[var(--critical-soft)] px-4 py-3 text-sm">
      <XCircle aria-hidden className="size-4 shrink-0" />
      <span className="flex-1">{error instanceof Error ? error.message : "Something went wrong."}</span>
      {retry && <Button onClick={retry}>Try again</Button>}
    </div>
  );
}

export function Note({ tone = "neutral", children }: { tone?: Tone; children: ReactNode }) {
  const color = TONES[tone];
  return (
    <div className="flex gap-2.5 rounded-md border border-line px-4 py-3 text-sm" style={{ background: color ? `var(${color}-soft)` : "var(--sunken)" }}>
      <Info aria-hidden className="mt-0.5 size-4 shrink-0" />
      <div className="min-w-0">{children}</div>
    </div>
  );
}

export const FixtureNote = () => (
  <Note tone="warning"><strong>Fixture data.</strong> This scan used recorded test data, not a live system.</Note>
);

export function Empty({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className="rounded-md border border-dashed border-line-strong bg-surface px-6 py-10 text-center">
      <p className="font-medium">{title}</p>
      {children && <p className="mx-auto mt-1 max-w-md text-sm text-ink-2">{children}</p>}
      {action && <div className="mt-4 flex justify-center gap-2">{action}</div>}
    </div>
  );
}

export function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
  }, []);
  return (
    <dialog
      ref={ref} aria-labelledby={id} onCancel={(e) => { e.preventDefault(); onClose(); }}
      className="m-auto max-h-[90vh] w-[min(36rem,calc(100vw-2rem))] overflow-y-auto rounded-lg border border-line bg-surface p-6 text-ink backdrop:bg-black/50"
    >
      <h2 id={id} className="mb-4 text-lg font-semibold">{title}</h2>
      {children}
    </dialog>
  );
}

export interface Column<T> { header: string; cell: (row: T) => ReactNode; numeric?: boolean; sort?: string }

/** Scrolls inside its own box, so wide tables never widen the page. */
export function Table<T>({ caption, columns, rows, rowKey, selected, sort, onSort }: {
  caption: string; columns: Column<T>[]; rows: T[]; rowKey: (row: T) => string; selected?: string;
  sort?: { key: string; order: string }; onSort?: (key: string) => void;
}) {
  return (
    <div className="overflow-x-auto" tabIndex={0} role="region" aria-label={caption}>
      <table className="w-full border-collapse text-sm">
        <caption className="sr-only">{caption}</caption>
        <thead>
          <tr className="border-b border-line bg-sunken text-left text-xs text-ink-2">
            {columns.map((c) => {
              const active = c.sort !== undefined && sort?.key === c.sort;
              return (
                <th key={c.header} scope="col" className={cx("whitespace-nowrap px-3 py-1.5 font-medium first:pl-4 last:pr-4", c.numeric && "text-right")}
                  aria-sort={active ? (sort.order === "asc" ? "ascending" : "descending") : undefined}>
                  {c.sort && onSort ? (
                    <button type="button" className="font-medium hover:text-ink hover:underline" onClick={() => { onSort(c.sort ?? ""); }}>
                      {c.header}{active && <span aria-hidden> {sort.order === "asc" ? "↑" : "↓"}</span>}
                    </button>
                  ) : c.header}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={rowKey(row)} aria-current={selected === rowKey(row) || undefined} className={cx("border-b border-line last:border-0 hover:bg-sunken", selected === rowKey(row) && "bg-accent-soft")}>
              {columns.map((c) => (
                <td key={c.header} className={cx("px-3 py-2 align-top first:pl-4 last:pr-4", c.numeric && "text-right tabular-nums")}>{c.cell(row)}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
