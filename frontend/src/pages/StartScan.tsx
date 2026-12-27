import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Upload } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { Badge, Button, buttonClass, Card, Empty, ErrorNote, Loading, PageHeader, Select } from "@/components/ui";
import { KINDS } from "@/lib/connectionFields";
import { words } from "@/lib/format";
import { useBlueprints, useConnections, useEnvironments, useMeta } from "@/lib/hooks";
import { api } from "@/services/api";

const RANGES = [[5, "Last 5 minutes"], [15, "Last 15 minutes"], [60, "Last hour"], [360, "Last 6 hours"], [1440, "Last 24 hours"]] as const;
const PROFILES = [["auto", "Detect automatically"], ["llm_inference", "LLM inference"], ["video_streaming", "Video streaming"], ["microservices", "Microservices"], ["data_processing", "Data processing"], ["general", "General"]] as const;

function toggled(set: Set<string>, id: string): Set<string> {
  const next = new Set(set);
  if (!next.delete(id)) next.add(id);
  return next;
}

function Choice({ checked, onChange, title, children, disabled }: { checked: boolean; onChange: () => void; title: string; children?: ReactNode; disabled?: boolean }) {
  return (
    <label className={`flex items-start gap-3 rounded-md border px-3 py-2 ${checked ? "border-accent bg-accent-soft" : "border-line"} ${disabled ? "opacity-60" : "cursor-pointer"}`}>
      <input type="checkbox" className="mt-0.5 size-4 shrink-0 accent-[var(--accent)]" checked={checked} disabled={disabled} onChange={onChange} />
      <span className="min-w-0"><span className="block break-words font-medium">{title}</span><span className="block text-sm text-ink-2">{children}</span></span>
    </label>
  );
}

export function StartScan() {
  const navigate = useNavigate();
  const client = useQueryClient();
  const environments = useEnvironments();
  const connections = useConnections();
  const blueprints = useBlueprints();
  const meta = useMeta();
  const [environment, setEnvironment] = useState("");
  const [excluded, setExcluded] = useState(new Set<string>());
  const [chosenBlueprints, setChosenBlueprints] = useState(new Set<string>());
  const [skippedAgents, setSkippedAgents] = useState(new Set<string>());
  const [range, setRange] = useState("15");
  const [profile, setProfile] = useState("auto");
  const first = environments.data?.[0]?.id;
  useEffect(() => { if (!environment && first) setEnvironment(first); }, [environment, first]);

  const upload = useMutation({
    mutationFn: async (files: File[]) => {
      for (const file of files) {
        const saved = await api.uploadBlueprint(file);
        setChosenBlueprints((all) => new Set(all).add(saved.id));
      }
    },
    onSettled: () => client.invalidateQueries({ queryKey: ["blueprints"] }),
  });
  const removeBlueprint = useMutation({
    mutationFn: (id: string) => api.deleteBlueprint(id),
    onSuccess: (_, id) => {
      setChosenBlueprints((all) => { const next = new Set(all); next.delete(id); return next; });
      return client.invalidateQueries({ queryKey: ["blueprints"] });
    },
  });

  const sources = (connections.data ?? []).filter((c) => c.environment_id === environment);
  const selected = sources.filter((c) => c.enabled && !excluded.has(c.id));
  const agents = (meta.data?.agents ?? []).filter((a) => !skippedAgents.has(a.name));
  const start = useMutation({
    mutationFn: () => api.createScan({
      environment_id: environment, connection_ids: selected.map((c) => c.id), blueprint_ids: [...chosenBlueprints],
      agents: agents.map((a) => a.name), profile, time_range_minutes: Number(range),
    }),
    onSuccess: async (scan) => { await client.invalidateQueries({ queryKey: ["scans"] }); await navigate(`/scans/${scan.id}`); },
  });

  const header = <PageHeader title="Start scan">Choose what to look at. Collection is read-only and nothing in your environment is changed.</PageHeader>;
  const error = environments.error ?? connections.error ?? blueprints.error ?? meta.error;
  if (error) return <>{header}<ErrorNote error={error} /></>;
  if (!environments.data || !connections.data || !blueprints.data || !meta.data) return <>{header}<Loading /></>;
  if (!environments.data.length) {
    return <>{header}<Empty title="Add an environment first" action={<Link to="/connections" className={buttonClass("primary")}>Go to connections</Link>}>Scans belong to an environment, so that later scans can be compared.</Empty></>;
  }
  const problem = !selected.length && !chosenBlueprints.size ? "Choose at least one data source or blueprint." : !agents.length ? "Choose at least one agent." : null;
  return (
    <>
      {header}
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); if (!start.isPending && !start.isSuccess) start.mutate(); }}>
        <Card title="Scope">
          <div className="grid gap-4 sm:grid-cols-3">
            <Select label="Environment" value={environment} onValue={(v) => { setEnvironment(v); setExcluded(new Set()); }} options={environments.data.map((e) => ({ value: e.id, label: e.name }))} />
            <Select label="Time range" value={range} onValue={setRange} options={RANGES.map(([v, label]) => ({ value: String(v), label }))} />
            <Select label="Workload type" value={profile} onValue={setProfile} options={PROFILES.map(([value, label]) => ({ value, label }))} />
          </div>
        </Card>
        <Card title="Data sources">
          {sources.length ? (
            <div className="grid gap-3 sm:grid-cols-2">
              {sources.map((c) => (
                <Choice key={c.id} title={c.name} disabled={!c.enabled} checked={c.enabled && !excluded.has(c.id)} onChange={() => { setExcluded((s) => toggled(s, c.id)); }}>
                  {KINDS[c.kind].label}{!c.enabled ? ", disabled" : c.last_test_ok === false ? ", last test failed" : ""}
                </Choice>
              ))}
            </div>
          ) : <p className="text-sm text-ink-2">This environment has no data sources. You can still scan a blueprint, or <Link className="underline" to="/connections">add a connection</Link>.</p>}
        </Card>
        <Card title="Blueprints (optional)" actions={
          <label className={`${buttonClass()} cursor-pointer focus-within:outline-2 focus-within:outline-offset-2 focus-within:outline-accent`}>
            <Upload aria-hidden className="size-4" />{upload.isPending ? "Uploading…" : "Upload files"}
            <input type="file" multiple className="sr-only" accept=".yaml,.yml,.json,.tpl,.tf,.md,.markdown,.txt,.mmd" disabled={upload.isPending}
              onChange={(e) => { const files = [...(e.target.files ?? [])]; e.target.value = ""; if (files.length) upload.mutate(files); }} />
          </label>
        }>
          <p className="mb-3 text-sm text-ink-2">Kubernetes manifests, Helm values, Compose files, Terraform or architecture notes. Files are only read, never executed.</p>
          {(upload.error ?? removeBlueprint.error) && <div className="mb-4"><ErrorNote error={upload.error ?? removeBlueprint.error} /></div>}
          <div className="grid gap-3 sm:grid-cols-2">
            {blueprints.data.map((b) => (
              <div key={b.id} className="relative">
                <Choice title={b.filename} checked={chosenBlueprints.has(b.id)} onChange={() => { setChosenBlueprints((s) => toggled(s, b.id)); }}>
                  {words(b.format)}, {b.summary.components} components, {b.summary.relationships} relationships
                </Choice>
                <button type="button" className="mt-1 text-xs text-ink-2 underline-offset-2 hover:underline" onClick={() => { removeBlueprint.mutate(b.id); }}>Delete {b.filename}</button>
              </div>
            ))}
          </div>
        </Card>
        <Card title="Agents" actions={<Badge>{agents.length} of {meta.data.agents.length} selected</Badge>}>
          <p className="mb-3 text-sm text-ink-2">The supervisor skips an agent when there is no data for it.</p>
          <div className="grid gap-3 sm:grid-cols-2">
            {meta.data.agents.map((a) => <Choice key={a.name} title={a.title} checked={!skippedAgents.has(a.name)} onChange={() => { setSkippedAgents((s) => toggled(s, a.name)); }}>{a.focus.charAt(0).toUpperCase() + a.focus.slice(1)}</Choice>)}
          </div>
        </Card>
        {start.error && <ErrorNote error={start.error} />}
        <div className="flex flex-wrap items-center gap-4">
          <Button type="submit" kind="primary" busy={start.isPending} disabled={Boolean(problem) || start.isSuccess}>Start scan</Button>
          {problem && <p className="text-sm text-ink-2">{problem}</p>}
        </div>
      </form>
    </>
  );
}
