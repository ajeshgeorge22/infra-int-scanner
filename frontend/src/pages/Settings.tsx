import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Badge, Button, Card, ErrorNote, Field, Loading, Note, PageHeader, Select } from "@/components/ui";
import { api } from "@/services/api";
import type { ProviderSettings, ProviderStatus } from "@/types/api";

const SHARING = [
  ["findings", "Findings and measured values", "Titles, facts and numbers. No log text."],
  ["evidence", "Findings and redacted log samples", "Also a few log lines per service, after secrets are removed."],
  ["none", "Nothing", "No model is called. Reports use built-in wording."],
] as const;

function Form({ status }: { status: ProviderStatus }) {
  const client = useQueryClient();
  const [form, setForm] = useState<ProviderSettings>(() => {
    const { provider, model, timeout_seconds, max_output_tokens, temperature, share_level } = status.active;
    return { provider, model, timeout_seconds, max_output_tokens, temperature, share_level };
  });
  const set = <K extends keyof ProviderSettings>(key: K, value: ProviderSettings[K]) => { setForm((f) => ({ ...f, [key]: value })); };
  const save = useMutation({ mutationFn: () => api.saveProvider(form), onSuccess: (next) => { client.setQueryData(["provider"], next); } });
  const test = useMutation({ mutationFn: () => api.testProvider(form) });
  const provider = status.providers.find((p) => p.provider === form.provider);
  return (
    <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); save.mutate(); }}>
      <Card title="Provider">
        <fieldset className="grid gap-3 sm:grid-cols-2">
          <legend className="sr-only">Provider</legend>
          {status.providers.map((p) => (
            <label key={p.provider} className={`flex items-start gap-3 rounded-md border px-3 py-2 ${form.provider === p.provider ? "border-accent bg-accent-soft" : "border-line"} ${p.configured ? "cursor-pointer" : "bg-sunken"}`}>
              <input type="radio" name="provider" className="mt-0.5 size-4 accent-[var(--accent)]" checked={form.provider === p.provider} disabled={!p.configured} onChange={() => { setForm((f) => ({ ...f, provider: p.provider, model: null })); test.reset(); save.reset(); }} />
              <span className="min-w-0 text-sm">
                <span className="block font-medium">{p.label}</span>
                <span className="block text-ink-2">{p.configured ? (p.external ? "API key found. Data leaves this machine." : "Runs locally.") : `Set ${p.requires ?? ""} in the backend environment to use this.`}</span>
              </span>
            </label>
          ))}
        </fieldset>
        {provider?.endpoint && <p className="mt-4 text-sm text-ink-2">Endpoint: <span className="font-mono text-xs">{provider.endpoint}</span>. It can only be changed in the backend environment.</p>}
      </Card>
      {form.provider !== "mock" && (
        <Card title="Options">
          <div className="grid gap-4 sm:grid-cols-2">
            <Field label="Model" hint={provider?.default_model ? `Leave empty to use ${provider.default_model}.` : "Required for this provider."}>{(p) => <input {...p} required={!provider?.default_model} value={form.model ?? ""} onChange={(e) => { set("model", e.target.value || null); }} />}</Field>
            <Field label="Timeout in seconds">{(p) => <input {...p} type="number" min={1} max={300} required value={form.timeout_seconds} onChange={(e) => { set("timeout_seconds", e.target.valueAsNumber); }} />}</Field>
            <Field label="Maximum output tokens">{(p) => <input {...p} type="number" min={256} max={32000} required value={form.max_output_tokens} onChange={(e) => { set("max_output_tokens", e.target.valueAsNumber); }} />}</Field>
            {provider?.supports_temperature && <Field label="Temperature (optional)" hint="Some models only accept their default.">{(p) => <input {...p} type="number" min={0} max={2} step={0.1} value={form.temperature ?? ""} onChange={(e) => { set("temperature", e.target.value === "" ? null : e.target.valueAsNumber); }} />}</Field>}
          </div>
        </Card>
      )}
      <Card title="Data sharing">
        <Select label="What the model may see" value={form.share_level} onValue={(v) => { set("share_level", v as ProviderSettings["share_level"]); }} options={SHARING.map(([value, label]) => ({ value, label }))} />
        <p className="mt-2 text-sm text-ink-2">{SHARING.find(([v]) => v === form.share_level)?.[2]} Credentials and raw logs are never sent.</p>
      </Card>
      {(save.error ?? test.error) && <ErrorNote error={save.error ?? test.error} />}
      {test.data && <Note tone={test.data.ok ? "good" : "critical"}>{test.data.message}</Note>}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" kind="primary" busy={save.isPending}>Save</Button><Button busy={test.isPending} onClick={() => { test.mutate(); }}>Test</Button>
        <span role="status">{save.isSuccess && <Badge tone="good">Saved. New scans use these settings.</Badge>}</span>
      </div>
    </form>
  );
}

export function Settings() {
  const { data, error, refetch } = useQuery({ queryKey: ["provider"], queryFn: api.provider });
  return (
    <>
      <PageHeader title="Model settings">The model writes summaries and suggests connections. It never produces measurements, and text with figures that are not in the data is discarded.</PageHeader>
      {error ? <ErrorNote error={error} retry={() => void refetch()} /> : data ? <Form status={data} /> : <Loading />}
    </>
  );
}
