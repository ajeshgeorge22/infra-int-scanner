import type {
  Blueprint, Comparison, Connection, ConnectionTest, Environment, Evidence, FindingChoice, FindingRow, InfraMap, Meta, NodesView,
  Overview, Page,
  ProviderSettings, ProviderStatus, Report, Scan, ScanDetail,
} from "@/types/api";

export class ApiError extends Error {
  constructor(message: string, readonly status: number, readonly code: string) {
    super(message);
  }
}

type Params = Record<string, string | number | boolean | string[] | undefined | null>;

export function query(params: Params): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    for (const item of Array.isArray(value) ? value : [value]) search.append(key, String(item));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/v1${path}`, init);
  } catch {
    throw new ApiError("Cannot reach the API. Check that the backend is running.", 0, "network");
  }
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { error?: { message: string; code: string } } | null;
    throw new ApiError(
      body?.error?.message ?? `The API is not available (HTTP ${String(response.status)}).`,
      response.status,
      body?.error?.code ?? "http_error",
    );
  }
  return (response.status === 204 ? undefined : await response.json()) as T;
}

const send = <T>(method: string, path: string, body?: unknown) =>
  request<T>(path, {
    method,
    ...(body === undefined ? {} : { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
  });

export interface NewScan {
  environment_id: string; connection_ids: string[]; blueprint_ids: string[]; agents: string[]; profile: string;
  time_range_minutes: number;
}
export interface ConnectionInput {
  environment_id: string; name: string; kind: string; config: Record<string, unknown>; secrets: Record<string, string>;
}

export const api = {
  meta: () => request<Meta>("/meta"),
  overview: (environment_id?: string) => request<Overview>(`/overview${query({ environment_id })}`),

  environments: () => request<Environment[]>("/environments"),
  createEnvironment: (name: string, description: string) => send<Environment>("POST", "/environments", { name, description }),
  deleteEnvironment: (id: string) => send<undefined>("DELETE", `/environments/${id}`),

  connections: () => request<Connection[]>("/connections"),
  createConnection: (body: ConnectionInput) => send<Connection>("POST", "/connections", body),
  updateConnection: (id: string, body: Partial<Pick<ConnectionInput, "name" | "config" | "secrets"> & { enabled: boolean }>) =>
    send<Connection>("PATCH", `/connections/${id}`, body),
  deleteConnection: (id: string) => send<undefined>("DELETE", `/connections/${id}`),
  testConnection: (id: string) => send<ConnectionTest>("POST", `/connections/${id}/test`),

  blueprints: () => request<Blueprint[]>("/blueprints"),
  uploadBlueprint: (file: File) => {
    const body = new FormData();
    body.append("file", file);
    return request<Blueprint>("/blueprints", { method: "POST", body });
  },
  deleteBlueprint: (id: string) => send<undefined>("DELETE", `/blueprints/${id}`),

  scans: (params: Params = {}) => request<Page<Scan>>(`/scans${query(params)}`),
  scan: (id: string) => request<ScanDetail>(`/scans/${id}`),
  createScan: (body: NewScan) => send<Scan>("POST", "/scans", body),
  cancelScan: (id: string) => send<Scan>("POST", `/scans/${id}/cancel`),
  evidence: (id: string, params: Params = {}) => request<Page<Evidence>>(`/scans/${id}/evidence${query(params)}`),
  report: (id: string) => request<Report>(`/scans/${id}/report`),
  reportUrl: (id: string, format: "json" | "markdown") => `/api/v1/scans/${id}/report${query({ format, download: true })}`,
  nodes: (id: string) => request<NodesView>(`/scans/${id}/nodes`),
  map: (id: string) => request<InfraMap>(`/scans/${id}/map`),
  compare: (base: string, target: string) => request<Comparison>(`/scans/compare${query({ base, target })}`),

  findings: (params: Params) => request<Page<FindingRow>>(`/findings${query(params)}`),
  updateFinding: (id: string, status: FindingChoice, note = "") => send<FindingRow>("PATCH", `/findings/${id}`, { status, note }),

  provider: () => request<ProviderStatus>("/provider"),
  saveProvider: (body: ProviderSettings) => send<ProviderStatus>("PUT", "/provider", body),
  testProvider: (body: ProviderSettings) => send<{ ok: boolean; message: string }>("POST", "/provider/test", body),
};
