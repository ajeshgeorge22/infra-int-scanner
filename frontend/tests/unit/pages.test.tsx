import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { vi } from "vitest";
import { FindingCard } from "@/components/FindingCard";
import { Connections } from "@/pages/Connections";
import { Nodes } from "@/pages/Nodes";
import { Overview } from "@/pages/Overview";
import { Settings } from "@/pages/Settings";
import { StartScan } from "@/pages/StartScan";
import type { FindingRow } from "@/types/api";

type Handler = (init: RequestInit) => [number, unknown] | Promise<[number, unknown]>;

/** Answers API calls from a table keyed by "METHOD /path". */
function mockApi(handlers: Record<string, Handler>) {
  const calls: { key: string; body: unknown }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: string, init: RequestInit = {}) => {
    const key = `${init.method ?? "GET"} ${input.replace("/api/v1", "").split("?")[0] ?? ""}`;
    calls.push({ key, body: typeof init.body === "string" ? (JSON.parse(init.body) as unknown) : undefined });
    const handler = handlers[key];
    if (!handler) throw new Error(`unexpected call: ${key}`);
    const [status, body] = await handler(init);
    return new Response(status === 204 ? null : JSON.stringify(body), { status });
  }));
  return calls;
}

function show(page: ReactNode) {
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter><Routes><Route index element={page} /><Route path="scans/:id" element={<p>scan page</p>} /></Routes></MemoryRouter>
    </QueryClientProvider>,
  );
}

const environment = { id: "e1", name: "Production", description: "", policy_overrides: {}, created_at: "2026-01-01T00:00:00Z", connection_count: 1 };
const connection = {
  id: "c1", environment_id: "e1", name: "Metrics", kind: "prometheus", config: { url: "http://prom:9090" }, secrets: { bearer_token: "********" },
  enabled: true, last_test_ok: true, last_test_message: "Connected.", last_test_at: null, last_collected_at: null, updated_at: "2026-01-01T00:00:00Z",
};
const meta = { agents: [{ name: "metrics", title: "Metrics Analysis Agent", focus: "latency" }], priorities: {}, categories: ["performance"] };

describe("connections page", () => {
  it("masks credentials and adds a connection", async () => {
    const calls = mockApi({
      "GET /environments": () => [200, [environment]], "GET /connections": () => [200, [connection]],
      "POST /connections": () => [201, { ...connection, id: "c2" }], "POST /connections/c2/test": () => [200, { ok: true, message: "Connected." }],
    });
    show(<Connections />);
    expect(await screen.findByText(/bearer_token \*{8}/)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Add connection to Production" }));
    const dialog = screen.getByRole("dialog");
    expect(within(dialog).getByLabelText(/Bearer token/)).toHaveAttribute("type", "password");
    await userEvent.type(within(dialog).getByLabelText("URL"), "http://other:9090");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save and test" }));
    await waitFor(() => { expect(screen.queryByRole("dialog")).not.toBeInTheDocument(); });
    expect(calls.find((c) => c.key === "POST /connections")?.body).toMatchObject({ kind: "prometheus", config: { url: "http://other:9090" }, secrets: {} });
  });
  it("shows server errors in the form", async () => {
    mockApi({
      "GET /environments": () => [200, [environment]], "GET /connections": () => [200, []],
      "POST /connections": () => [422, { error: { code: "invalid_connection", message: "url: must be a URL" } }],
    });
    show(<Connections />);
    await userEvent.click(await screen.findByRole("button", { name: "Add connection to Production" }));
    await userEvent.type(screen.getByLabelText("URL"), "nope");
    await userEvent.click(screen.getByRole("button", { name: "Save and test" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("must be a URL");
  });
});

describe("start scan page", () => {
  const handlers = { "GET /environments": () => [200, [environment]], "GET /connections": () => [200, [connection]], "GET /blueprints": () => [200, []], "GET /meta": () => [200, meta] } satisfies Record<string, Handler>;
  it("submits once, even on a double click", async () => {
    let release: () => void = () => undefined;
    const calls = mockApi({ ...handlers, "POST /scans": () => new Promise((resolve) => { release = () => { resolve([202, { id: "s1" }]); }; }) });
    show(<StartScan />);
    const button = await screen.findByRole("button", { name: "Start scan" });
    await waitFor(() => { expect(button).toBeEnabled(); });
    await userEvent.dblClick(button);
    release();
    expect(await screen.findByText("scan page")).toBeInTheDocument();
    expect(calls.filter((c) => c.key === "POST /scans")).toHaveLength(1);
  });
  it("needs something to scan", async () => {
    mockApi(handlers);
    show(<StartScan />);
    await userEvent.click(await screen.findByRole("checkbox", { name: /Metrics\s?Prometheus/ }));
    expect(screen.getByRole("button", { name: "Start scan" })).toBeDisabled();
    expect(screen.getByText("Choose at least one data source or blueprint.")).toBeInTheDocument();
  });
});

const finding: FindingRow = {
  id: "f1", scan_id: "s1", environment_id: "e1", environment_name: "Production", number: "F-001", fingerprint: "x", issue: "missing_limits", agent: "infrastructure",
  category: "reliability_capacity", title: "orders has no limits", description: "No limits are set.", impact: "It can use up the node.", priority: "medium", confidence: 0.9,
  resource: "shop/Deployment/orders", component: "orders", evidence_refs: [], facts: ["No CPU limit"], inferences: [], limitations: [], contributing_agents: ["infrastructure"],
  recommended_action: "Set requests and limits.", observed_from: null, observed_to: null, status: "open", mark: null, created_at: "2026-01-01T00:00:00Z",
  remediation: { steps: ["Measure use", "Set limits"], example: "resources: {}", example_notes: [], commands: ["kubectl top pods"], optimization: "Lower requests free capacity.", verify: "The next scan sees limits." },
};

describe("finding card", () => {
  const evidence = { "GET /scans/s1/evidence": () => [200, { items: [], total: 0 }] } satisfies Record<string, Handler>;
  it("shows how to correct a finding and sends the mark with its note", async () => {
    const calls = mockApi({ ...evidence, "PATCH /findings/f1": () => [200, { ...finding, status: "corrected" }] });
    show(<FindingCard finding={finding} />);
    await userEvent.click(screen.getByRole("button", { name: /orders has no limits/ }));
    for (const text of ["Set limits", "resources: {}", "kubectl top pods", "Lower requests free capacity.", "The next scan sees limits."]) expect(screen.getByText(text)).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Mark as corrected" }));
    const dialog = screen.getByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Note (optional)"), "limits added");
    await userEvent.click(within(dialog).getByRole("button", { name: "Mark as corrected" }));
    await waitFor(() => { expect(screen.queryByRole("dialog")).not.toBeInTheDocument(); });
    expect(calls.find((c) => c.key === "PATCH /findings/f1")?.body).toEqual({ status: "corrected", note: "limits added" });
  });
  it("says when a marked finding is still there, and copes with old scans without measures", async () => {
    mockApi(evidence);
    show(<FindingCard startOpen finding={{ ...finding, remediation: null, status: "reopened", mark: { marked_as: "corrected", marked_at: "2026-01-01T00:00:00Z", note: "limits added", outcome: "still_present", message: "Marked as corrected, but still present." } }} />);
    expect(screen.getByText("Still present")).toBeInTheDocument();
    expect(screen.getByText("Marked as corrected, but still present.")).toBeInTheDocument();
    expect(screen.getByText("Your note: limits added")).toBeInTheDocument();
    expect(screen.getByText("Set requests and limits.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Mark as corrected" })).toBeInTheDocument();
    await waitFor(() => { expect(screen.queryByRole("status")).not.toBeInTheDocument(); });
  });

  it("does not call a later scan this scan", () => {
    mockApi(evidence);
    show(<FindingCard startOpen finding={{ ...finding, status: "confirmed", mark: { marked_as: "corrected", marked_at: "2026-01-01T00:00:00Z", note: "", outcome: "confirmed", message: "This scan looked at the same data and did not find it again.", scan_id: "s2" } }} />);
    expect(screen.getByText("A later scan looked at the same data and did not find it again.")).toBeInTheDocument();
  });
});

describe("nodes page", () => {
  it("explains why an old scan has no statistics", async () => {
    mockApi({ "GET /scans": () => [200, { items: [{ id: "s1", has_report: true, window_end: "2026-01-01T00:00:00Z", environment_name: "Production", finding_counts: {} }], total: 1 }], "GET /scans/s1/nodes": () => [200, { scan_id: "s1", available: false, nodes: [], points: {}, findings: [] }] });
    show(<Nodes />);
    expect(await screen.findByText("This scan has no statistics per node")).toBeInTheDocument();
  });
});

describe("overview page", () => {
  it("guides a new user", async () => {
    mockApi({ "GET /environments": () => [200, []], "GET /scans": () => [200, { items: [], total: 0 }], "GET /overview": () => [200, { connections: { total: 0, enabled: 0, failing: 0, environments: 0 }, recent_scans: [], latest: null }] });
    show(<Overview />);
    expect(await screen.findByText("Connect an environment to begin")).toBeInTheDocument();
  });
  it("offers a retry when the API is down", async () => {
    mockApi({ "GET /environments": () => [200, []], "GET /scans": () => [200, { items: [], total: 0 }], "GET /overview": () => [503, {}] });
    show(<Overview />);
    expect(await screen.findByRole("alert")).toHaveTextContent("HTTP 503");
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });
});

describe("model settings page", () => {
  it("disables providers without a key", async () => {
    const providers = [
      { provider: "mock", label: "Mock (deterministic)", configured: true, external: false, default_model: "deterministic", endpoint: null, requires: null, supports_temperature: false },
      { provider: "openai", label: "OpenAI", configured: false, external: true, default_model: null, endpoint: "https://api.openai.com/v1", requires: "OPENAI_API_KEY", supports_temperature: true },
    ];
    mockApi({ "GET /provider": () => [200, { active: { provider: "mock", model: null, timeout_seconds: 45, max_output_tokens: 8000, temperature: null, share_level: "findings", resolved_model: "deterministic" }, providers }] });
    show(<Settings />);
    expect(await screen.findByRole("radio", { name: /OpenAI/ })).toBeDisabled();
    expect(screen.getByText(/Set OPENAI_API_KEY/)).toBeInTheDocument();
  });
});
