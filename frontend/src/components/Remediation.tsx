import { Check, Copy, Wrench } from "lucide-react";
import { useState } from "react";
import type { Remediation } from "@/types/api";

function Code({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => { setCopied(false); }, 2000);
    } catch {
      setCopied(false); // The browser refused. The text can still be selected.
    }
  };
  return (
    <figure className="overflow-hidden rounded border border-line">
      <div className="flex items-center justify-between border-b border-line bg-sunken pl-3 pr-1 text-xs text-ink-2">
        <figcaption>{label}</figcaption>
        <button type="button" className="no-print inline-flex min-h-7 items-center gap-1.5 rounded px-2 hover:text-ink" onClick={() => void copy()}>
          {copied ? <Check aria-hidden className="size-3.5" /> : <Copy aria-hidden className="size-3.5" />}<span aria-live="polite">{copied ? "Copied" : "Copy"}</span>
        </button>
      </div>
      <pre className="overflow-x-auto bg-surface px-3 py-2.5 font-mono text-xs leading-relaxed" tabIndex={0} role="region" aria-label={label}>{text}</pre>
    </figure>
  );
}

/** How to correct a finding. The platform only shows this; it never changes the scanned system. */
export function RemediationView({ action, remediation: r }: { action: string; remediation?: Remediation | null }) {
  return (
    <div className="avoid-break min-w-0 rounded-md border border-line bg-surface p-4 text-sm">
      <h4 className="flex items-center gap-2 font-semibold"><Wrench aria-hidden className="size-4 text-accent" />Corrective measures</h4>
      <p className="mt-1">{action}</p>
      {r && (
        <div className="mt-3 space-y-4">
          <ol className="list-decimal space-y-1.5 pl-5 marker:text-ink-2">{r.steps.map((s) => <li key={s} className="pl-1">{s}</li>)}</ol>
          {r.example && (
            <div>
              <Code label="Change in the manifest" text={r.example} />
              {r.example_notes.length > 0 && <ul className="mt-2 list-disc space-y-0.5 pl-5 text-xs text-ink-2">{r.example_notes.map((n) => <li key={n}>{n}</li>)}</ul>}
            </div>
          )}
          {r.commands.length > 0 && <Code label="Commands to look closer (read-only)" text={r.commands.join("\n")} />}
          {r.optimization && <div><h5 className="font-semibold">Optimization</h5><p className="mt-0.5">{r.optimization}</p></div>}
          <div><h5 className="font-semibold">Done when</h5><p className="mt-0.5">{r.verify}</p></div>
        </div>
      )}
    </div>
  );
}
