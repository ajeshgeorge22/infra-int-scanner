import type { Connection, ConnectionKind } from "@/types/api";

export interface FieldSpec {
  key: string; label: string; hint?: string; placeholder?: string; required?: boolean;
  type?: "text" | "secret" | "list" | "boolean" | "number" | "textarea" | "json"; default?: string | boolean;
}

const url = (placeholder: string, hint?: string): FieldSpec => ({ key: "url", label: "URL", placeholder, required: true, hint });
const common: FieldSpec[] = [
  { key: "timeout_seconds", label: "Timeout in seconds", type: "number", default: "10" },
  { key: "verify_tls", label: "Verify TLS certificates", type: "boolean", default: true },
];
const FROM_CONTAINER = "Use an address the backend can reach. From Docker, localhost means the container itself.";

export const KINDS: Record<ConnectionKind, { label: string; description: string; fields: FieldSpec[] }> = {
  kubernetes: {
    label: "Kubernetes", description: "Reads workloads, pods, nodes and events. It needs a read-only service account.",
    fields: [
      { key: "api_server", label: "API server URL", placeholder: "https://cluster.example:6443", required: true, hint: FROM_CONTAINER },
      { key: "namespaces", label: "Namespaces", type: "list", placeholder: "shop, payments", required: true, hint: "Only these namespaces are read. Separate names with commas." },
      { key: "token", label: "Service account token", type: "secret" },
      { key: "ca_certificate", label: "Cluster CA certificate (PEM)", type: "textarea" },
      { key: "include_nodes", label: "Read node status", type: "boolean", default: true },
      { key: "collect_logs", label: "Read recent pod logs", type: "boolean", default: false },
      ...common,
    ],
  },
  prometheus: {
    label: "Prometheus", description: "Runs a fixed set of queries for latency, errors, saturation and traffic.",
    fields: [
      url("http://prometheus:9090", FROM_CONTAINER),
      { key: "service_label", label: "Label that names a component", default: "service", hint: "Often service, app or job." },
      { key: "scope_selector", label: "Limit to labels", placeholder: 'namespace="shop"', hint: "Optional label matchers added to every query." },
      { key: "metric_mappings", label: "Custom queries (JSON)", type: "json", placeholder: '{"latency_p95": "my_latency_p95"}', hint: "Optional. Replaces the built-in query for a metric key. The connector guide lists the keys." },
      { key: "bearer_token", label: "Bearer token", type: "secret" },
      ...common,
    ],
  },
  grafana: {
    label: "Grafana", description: "Lists dashboards so that reports can link to them. Numbers still come from the metrics source.",
    fields: [
      url("http://grafana:3000", FROM_CONTAINER),
      { key: "public_url", label: "Browser URL for links", placeholder: "http://localhost:3180" },
      { key: "dashboard_tag", label: "Only dashboards with this tag" },
      { key: "api_token", label: "Service account token", type: "secret" },
      ...common,
    ],
  },
  elasticsearch: {
    label: "Elasticsearch", description: "Reads recent warnings and errors from the indices you name.",
    fields: [
      url("http://elasticsearch:9200", FROM_CONTAINER),
      { key: "index", label: "Index pattern", placeholder: "app-logs-*", required: true },
      { key: "kibana_url", label: "Kibana URL for links", placeholder: "http://localhost:5601" },
      { key: "service_field", label: "Service field", default: "service.name" },
      { key: "level_field", label: "Level field", default: "log.level", hint: "Must be a keyword field." },
      { key: "message_field", label: "Message field", default: "message" },
      { key: "api_key", label: "API key", type: "secret" },
      { key: "username", label: "Username", type: "secret", hint: "Only used without an API key." },
      { key: "password", label: "Password", type: "secret" },
      ...common,
    ],
  },
  splunk: {
    label: "Splunk", description: "Searches one index through the management API, usually on port 8089.",
    fields: [
      url("https://splunk.example:8089", FROM_CONTAINER),
      { key: "index", label: "Index", placeholder: "app_logs", required: true },
      { key: "service_field", label: "Service field", default: "service" },
      { key: "level_field", label: "Level field", default: "level" },
      { key: "token", label: "Authentication token", type: "secret" },
      ...common,
    ],
  },
};

export type FormValues = Record<string, string | boolean>;

export function initialValues(kind: ConnectionKind, existing?: Connection): FormValues {
  return Object.fromEntries(KINDS[kind].fields.map((f) => {
    if (f.type === "secret") return [f.key, ""];
    const value = existing?.config[f.key];
    if (value === undefined || value === null) return [f.key, existing && f.type !== "boolean" ? "" : (f.default ?? (f.type === "boolean" ? false : ""))];
    if (typeof value === "boolean") return [f.key, value];
    if (f.type === "list") return [f.key, (value as string[]).join(", ")];
    if (f.type === "json") return [f.key, Object.keys(value).length ? JSON.stringify(value) : ""];
    return [f.key, typeof value === "string" ? value : JSON.stringify(value)];
  }));
}

/** Splits form values into config and credentials. Throws with a readable message on malformed JSON. */
export function toPayload(kind: ConnectionKind, values: FormValues): { config: Record<string, unknown>; secrets: Record<string, string> } {
  const config: Record<string, unknown> = kind === "kubernetes" ? { auth: "token" } : {};
  const secrets: Record<string, string> = {};
  for (const field of KINDS[kind].fields) {
    const value = values[field.key];
    if (value === undefined || value === "") continue;
    if (typeof value === "boolean") config[field.key] = value;
    else if (field.type === "secret") secrets[field.key] = value;
    else if (field.type === "list") config[field.key] = value.split(",").map((v) => v.trim()).filter(Boolean);
    else if (field.type === "number") config[field.key] = Number(value);
    else if (field.type === "json") {
      try {
        config[field.key] = JSON.parse(value) as unknown;
      } catch {
        throw new Error(`${field.label}: this is not valid JSON.`);
      }
    } else config[field.key] = value;
  }
  return { config, secrets };
}
