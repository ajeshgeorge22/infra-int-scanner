import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CircleDashed, CircleSlash, Plus, XCircle } from "lucide-react";
import { type FormEvent, useState } from "react";
import { Badge, Button, Card, Dialog, Empty, ErrorNote, Field, Loading, PageHeader, Select } from "@/components/ui";
import { type FieldSpec, initialValues, KINDS, toPayload } from "@/lib/connectionFields";
import { formatDate, timeAgo } from "@/lib/format";
import { useConnections, useEnvironments } from "@/lib/hooks";
import { api } from "@/services/api";
import type { Connection, ConnectionKind, Environment } from "@/types/api";

function useRefresh() {
  const client = useQueryClient();
  return () => Promise.all(["connections", "environments", "overview"].map((key) => client.invalidateQueries({ queryKey: [key] })));
}

function EnvironmentForm({ onClose }: { onClose: () => void }) {
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const refresh = useRefresh();
  const save = useMutation({ mutationFn: () => api.createEnvironment(name, description), onSuccess: async () => { await refresh(); onClose(); } });
  const submit = (e: FormEvent) => { e.preventDefault(); save.mutate(); };
  return (
    <Dialog title="Add environment" onClose={onClose}>
      <form className="space-y-4" onSubmit={submit}>
        <Field label="Name" hint="For example Production or Staging.">{(p) => <input {...p} required maxLength={100} value={name} onChange={(e) => { setName(e.target.value); }} />}</Field>
        <Field label="Description (optional)">{(p) => <input {...p} value={description} onChange={(e) => { setDescription(e.target.value); }} />}</Field>
        {save.error && <ErrorNote error={save.error} />}
        <div className="flex justify-end gap-2"><Button kind="quiet" onClick={onClose}>Cancel</Button><Button kind="primary" type="submit" busy={save.isPending}>Add environment</Button></div>
      </form>
    </Dialog>
  );
}

function FormField({ field, value, stored, onChange }: { field: FieldSpec; value: string | boolean; stored: boolean; onChange: (v: string | boolean) => void }) {
  if (typeof value === "boolean") {
    return <label className="flex items-center gap-2 text-sm"><input type="checkbox" className="size-4 accent-[var(--accent)]" checked={value} onChange={(e) => { onChange(e.target.checked); }} />{field.label}</label>;
  }
  const secret = field.type === "secret";
  const label = field.required || field.default !== undefined ? field.label : `${field.label} (optional)`;
  return (
    <Field label={label} hint={field.hint}>
      {(p) => field.type === "textarea" ? (
        <textarea {...p} rows={3} className={`${p.className} font-mono text-xs`} value={value} onChange={(e) => { onChange(e.target.value); }} />
      ) : (
        <input {...p} type={secret ? "password" : field.type === "number" ? "number" : "text"} autoComplete={secret ? "new-password" : "off"} required={field.required}
          min={field.type === "number" ? 1 : undefined} max={field.type === "number" ? 60 : undefined}
          placeholder={secret && stored ? "Stored. Leave empty to keep it" : field.placeholder} value={value} onChange={(e) => { onChange(e.target.value); }} />
      )}
    </Field>
  );
}

function ConnectionForm({ environment, existing, onClose }: { environment: Environment; existing?: Connection; onClose: () => void }) {
  const [kind, setKind] = useState<ConnectionKind>(existing?.kind ?? "prometheus");
  const [name, setName] = useState(existing?.name ?? KINDS[kind].label);
  const [values, setValues] = useState(() => initialValues(kind, existing));
  const refresh = useRefresh();
  const save = useMutation({
    mutationFn: async () => {
      const payload = toPayload(kind, values);
      const saved = existing
        ? await api.updateConnection(existing.id, { name, ...payload, config: { ...(existing.config.auth ? { auth: existing.config.auth } : {}), ...payload.config } })
        : await api.createConnection({ environment_id: environment.id, name, kind, ...payload });
      await api.testConnection(saved.id);
    },
    onSuccess: onClose,
    onSettled: refresh,
  });
  const choose = (next: string) => {
    const k = next as ConnectionKind;
    if (name === KINDS[kind].label) setName(KINDS[k].label);
    setKind(k);
    setValues(initialValues(k));
  };
  return (
    <Dialog title={existing ? `Edit ${existing.name}` : `Add connection to ${environment.name}`} onClose={onClose}>
      <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
        {!existing && <Select label="Type" value={kind} onValue={choose} options={Object.entries(KINDS).map(([value, k]) => ({ value, label: k.label }))} />}
        <p className="text-sm text-ink-2">{KINDS[kind].description}</p>
        <Field label="Name">{(p) => <input {...p} required maxLength={100} value={name} onChange={(e) => { setName(e.target.value); }} />}</Field>
        {KINDS[kind].fields.map((f) => (
          <FormField key={`${kind}.${f.key}`} field={f} value={values[f.key] ?? ""} stored={Boolean(existing?.secrets[f.key])} onChange={(v) => { setValues((all) => ({ ...all, [f.key]: v })); }} />
        ))}
        {save.error && <ErrorNote error={save.error} />}
        <div className="flex justify-end gap-2"><Button kind="quiet" onClick={onClose}>Cancel</Button><Button kind="primary" type="submit" busy={save.isPending}>Save and test</Button></div>
      </form>
    </Dialog>
  );
}

function ConnectionStatus({ connection: c }: { connection: Connection }) {
  if (!c.enabled) return <Badge icon={CircleSlash}>Disabled</Badge>;
  if (c.last_test_ok === null) return <Badge icon={CircleDashed}>Not tested</Badge>;
  return c.last_test_ok ? <Badge tone="good" icon={CheckCircle2}>Connected</Badge> : <Badge tone="critical" icon={XCircle}>Failing</Badge>;
}

function ConnectionRow({ connection: c, onEdit }: { connection: Connection; onEdit: () => void }) {
  const refresh = useRefresh();
  const [confirming, setConfirming] = useState(false);
  const test = useMutation({ mutationFn: () => api.testConnection(c.id), onSettled: refresh });
  const toggle = useMutation({ mutationFn: () => api.updateConnection(c.id, { enabled: !c.enabled }), onSettled: refresh });
  const remove = useMutation({ mutationFn: () => api.deleteConnection(c.id), onSuccess: refresh });
  const error = test.error ?? toggle.error ?? remove.error;
  const address = String(c.config.url ?? c.config.api_server ?? c.config.kubeconfig_file ?? "In cluster");
  return (
    <li className="py-4 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="flex flex-wrap items-center gap-2 font-medium">{c.name}<ConnectionStatus connection={c} /></p>
          <p className="mt-0.5 break-all text-sm text-ink-2">{KINDS[c.kind].label}, <span className="font-mono text-xs">{address}</span></p>
          <p className="mt-0.5 text-sm text-ink-2">
            Last collected: <span title={formatDate(c.last_collected_at)}>{timeAgo(c.last_collected_at)}</span>
            {Object.keys(c.secrets).length > 0 && <>. Credentials: {Object.entries(c.secrets).map(([k, v]) => `${k} ${v}`).join(", ")}</>}
          </p>
          {c.last_test_message && <p className="mt-1 text-sm">{c.last_test_message}</p>}
        </div>
        <div className="flex flex-wrap gap-1">
          <Button busy={test.isPending} onClick={() => { test.mutate(); }} aria-label={`Test ${c.name}`}>Test</Button>
          <Button kind="quiet" onClick={onEdit} aria-label={`Edit ${c.name}`}>Edit</Button>
          <Button kind="quiet" busy={toggle.isPending} onClick={() => { toggle.mutate(); }} aria-label={`${c.enabled ? "Disable" : "Enable"} ${c.name}`}>{c.enabled ? "Disable" : "Enable"}</Button>
          <Button kind="quiet" onClick={() => { setConfirming(true); }} aria-label={`Remove ${c.name}`}>Remove</Button>
        </div>
      </div>
      {error && <div className="mt-3"><ErrorNote error={error} /></div>}
      {confirming && (
        <Dialog title={`Remove ${c.name}?`} onClose={() => { setConfirming(false); }}>
          <p>Its settings and stored credentials are deleted. Past scans and reports stay available.</p>
          <div className="mt-5 flex justify-end gap-2"><Button kind="quiet" onClick={() => { setConfirming(false); }}>Keep it</Button><Button kind="danger" busy={remove.isPending} onClick={() => { remove.mutate(); }}>Remove connection</Button></div>
        </Dialog>
      )}
    </li>
  );
}

function EnvironmentCard({ environment, connections }: { environment: Environment; connections: Connection[] }) {
  const [form, setForm] = useState<{ existing?: Connection } | null>(null);
  const [confirming, setConfirming] = useState(false);
  const refresh = useRefresh();
  const remove = useMutation({ mutationFn: () => api.deleteEnvironment(environment.id), onSuccess: refresh });
  return (
    <Card title={environment.name} actions={
      <div className="flex gap-1">
        <Button kind="quiet" onClick={() => { setConfirming(true); }} aria-label={`Delete ${environment.name}`}>Delete</Button>
        <Button onClick={() => { setForm({}); }} aria-label={`Add connection to ${environment.name}`}><Plus aria-hidden className="size-4" />Add connection</Button>
      </div>
    }>
      {environment.description && <p className="mb-3 text-sm text-ink-2">{environment.description}</p>}
      {connections.length ? (
        <ul className="divide-y divide-line">{connections.map((c) => <ConnectionRow key={c.id} connection={c} onEdit={() => { setForm({ existing: c }); }} />)}</ul>
      ) : <p className="text-sm text-ink-2">No data sources yet. Add Prometheus or Kubernetes to analyze live state.</p>}
      {form && <ConnectionForm environment={environment} existing={form.existing} onClose={() => { setForm(null); }} />}
      {confirming && (
        <Dialog title={`Delete ${environment.name}?`} onClose={() => { setConfirming(false); }}>
          <p>This also deletes its {connections.length} connections and every scan and report of this environment. It cannot be undone.</p>
          {remove.error && <div className="mt-3"><ErrorNote error={remove.error} /></div>}
          <div className="mt-5 flex justify-end gap-2"><Button kind="quiet" onClick={() => { setConfirming(false); }}>Keep it</Button><Button kind="danger" busy={remove.isPending} onClick={() => { remove.mutate(); }}>Delete environment</Button></div>
        </Dialog>
      )}
    </Card>
  );
}

export function Connections() {
  const [adding, setAdding] = useState(false);
  const environments = useEnvironments();
  const connections = useConnections();
  const error = environments.error ?? connections.error;
  const add = <Button kind="primary" onClick={() => { setAdding(true); }}><Plus aria-hidden className="size-4" />Add environment</Button>;
  return (
    <>
      <PageHeader title="Connections" actions={environments.data?.length ? add : undefined}>An environment groups the data sources that describe one system. All access is read-only.</PageHeader>
      {error ? <ErrorNote error={error} retry={() => { void environments.refetch(); void connections.refetch(); }} />
        : !environments.data || !connections.data ? <Loading />
        : environments.data.length === 0 ? <Empty title="No environments yet" action={add}>Create one, then add the data sources that belong to it.</Empty>
        : <div className="space-y-4">{environments.data.map((e) => <EnvironmentCard key={e.id} environment={e} connections={connections.data.filter((c) => c.environment_id === e.id)} />)}</div>}
      {adding && <EnvironmentForm onClose={() => { setAdding(false); }} />}
    </>
  );
}
