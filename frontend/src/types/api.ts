export type Priority = "critical" | "high" | "medium" | "low" | "informational";
export type ScanStatus = "queued" | "running" | "completed" | "partial" | "failed" | "cancelled";
export type Health = "critical" | "degraded" | "at_risk" | "healthy" | "unknown";
export type ConnectionKind = "kubernetes" | "prometheus" | "grafana" | "elasticsearch" | "splunk";
export type Basis = "observed" | "declared";
export type Point = [number, number];

export interface Page<T> { items: T[]; total: number }

export interface Environment {
  id: string; name: string; description: string; policy_overrides: Record<string, unknown>;
  created_at: string; connection_count: number;
}

export interface Connection {
  id: string; environment_id: string; name: string; kind: ConnectionKind; config: Record<string, unknown>;
  secrets: Record<string, string>; enabled: boolean; last_test_ok: boolean | null; last_test_message: string | null;
  last_test_at: string | null; last_collected_at: string | null; updated_at: string;
}

export interface ConnectionTest { ok: boolean; message: string; latency_ms: number | null }

export interface Blueprint {
  id: string; filename: string; format: string; created_at: string;
  summary: { workloads: string[]; components: number; relationships: number; warnings: string[] };
}

export interface Usage {
  provider: string; model: string; calls: number; input_tokens: number; output_tokens: number; cost_usd: number | null;
}

export interface Scan {
  id: string; environment_id: string; environment_name: string; status: ScanStatus;
  params: { time_range_minutes: number; profile: string; agents: string[]; blueprint_ids: string[]; connection_ids: string[] };
  window_start: string; window_end: string; created_at: string; started_at: string | null; finished_at: string | null;
  duration_seconds: number | null; cancel_requested: boolean; error: string | null; health: Health | null;
  finding_counts: Partial<Record<Priority, number>>; usage: Partial<Usage>; fixture_data: boolean; has_report: boolean;
}

export interface ScanTask {
  kind: "collect" | "agent" | "report"; name: string;
  status: "pending" | "running" | "succeeded" | "failed" | "skipped" | "cancelled";
  message: string; data: Record<string, unknown>; started_at: string | null; finished_at: string | null;
}
export interface ScanEvent { id: number; stage: string; level: string; message: string; created_at: string }
export interface ScanDetail extends Scan { tasks: ScanTask[]; events: ScanEvent[] }

export type FindingStatus = "open" | "acknowledged" | "corrected" | "not_needed" | "confirmed" | "reopened";
/** What a person can set. The other states are the result of a scan. */
export type FindingChoice = "open" | "acknowledged" | "corrected" | "not_needed";
export type FollowUpOutcome =
  | "still_present" | "returned" | "more_urgent" | "confirmed" | "not_checked" | "still_not_needed" | "gone" | "known";
export interface Remediation {
  steps: string[]; example: string | null; example_notes: string[]; commands: string[]; optimization: string | null; verify: string;
}
export interface FollowUp {
  fingerprint: string; title: string; component: string; marked_as: FindingStatus; marked_at: string; note: string;
  outcome: FollowUpOutcome; status: FindingStatus; message: string; finding: string | null;
}

export interface Finding {
  id: string; fingerprint: string; issue: string; agent: string; category: string; title: string; description: string;
  impact: string; priority: Priority; confidence: number; resource: string; component: string; evidence_refs: string[];
  facts: string[]; inferences: string[]; limitations: string[]; contributing_agents: string[]; recommended_action: string;
  observed_from: string | null; observed_to: string | null; remediation?: Remediation | null;
}
export interface FindingRow extends Finding {
  scan_id: string; environment_id: string; environment_name: string; number: string;
  status: FindingStatus; created_at: string;
  mark: null | {
    marked_as: FindingStatus; marked_at: string; note: string; outcome?: FollowUpOutcome; message?: string; scan_id?: string;
    checked_at?: string;
  };
}

export interface Stats {
  min: number; avg: number; p95: number; max: number; last: number; early_avg: number; recent_avg: number;
  text: Record<"min" | "avg" | "p95" | "max" | "last" | "early_avg" | "recent_avg", string>;
  change: number | null; samples: number; coverage: number;
}
export interface NodeMetric { metric: string; title: string; unit: string | null; ref: string; threshold: number | null; stats: Stats }
export type NodeStatus = "ready" | "not_ready" | "unknown";
interface Capacity {
  unit: string; allocatable: number; requested: number; ratio: number | null; allocatable_text: string; requested_text: string;
}
type WorkloadUse = Stats & { ref: string; unit: string | null };
export interface NodeWorkload {
  name: string; namespace: string | null; kind: string | null; ref: string | null;
  pods: { name: string; phase: string; node: string | null; restarts: number }[]; pods_elsewhere: number;
  cpu: WorkloadUse | null; memory: WorkloadUse | null;
}
export interface NodeStatistics {
  name: string; ref: string | null; status: NodeStatus; roles: string[]; problems: string[]; kubelet: string | null;
  capacity: { cpu: Capacity; memory: Capacity } | null; metrics: NodeMetric[]; workloads: NodeWorkload[]; findings: string[];
  advice: { text: string; refs: string[] }[]; notes: string[];
}
export interface NodesView {
  scan_id: string; available: boolean; nodes: NodeStatistics[]; points: Record<string, Point[]>;
  findings: { id: string; number: string; title: string; component: string; priority: Priority; status: FindingStatus }[];
}

export interface Evidence {
  ref: string; kind: string; resource: string; title: string; nature: Basis; metric: string | null; unit: string | null;
  value: number | null; observed_at: string; window_start: string | null; window_end: string | null;
  data: Record<string, unknown> & { points?: Point[]; stats?: Record<string, number> };
  provenance: {
    source: string; connection_name: string | null; query: string | null; location: string | null; fixture: boolean;
    assumptions: string[];
  };
}

export interface Measurement {
  ref: string; title: string; metric: string; component: string; unit: string | null; recent: number; max: number;
  recent_text: string; max_text: string; samples: number;
}

export interface Report {
  generated_at: string;
  scan: { id: string; environment: string; window_start: string; window_end: string; blueprints: string[]; fixture_data: boolean };
  health: { status: Health; reason: string };
  executive_summary: string; key_risks: string[]; narrative_source: string;
  infrastructure_overview: {
    workloads: number | null; services: number | null; nodes: number | null; dashboards: { title: string; url: string }[];
  };
  observed_architecture: {
    components: string[];
    workloads: { name: string; kind: string; namespace: string; desired: number; ready: number; restarts: number; ref: string }[];
    relationships: { source: string; target: string; kind: string; nature: Basis; evidence_refs: string[] }[];
  };
  blueprint_comparison: {
    available: boolean; documents: string[]; matched: string[]; declared_not_observed: string[];
    observed_not_declared: string[]; drift_findings: string[]; warnings: string[];
  };
  sections: { key: string; title: string; summary: string; findings: string[]; measurements: Measurement[] }[];
  findings: Finding[];
  recommendations: {
    title: string; action: string; rationale: string; priority: Priority; resources: string[]; findings: string[];
  }[];
  correlations: { components: string[]; statement: string; findings: string[]; evidence_refs: string[]; confidence: number }[];
  conflicts: { component: string; statement: string; evidence_refs: string[] }[];
  hypotheses: { agent: string; statement: string; evidence_refs: string[] }[];
  agents: { agent: string; status: string; summary: string; findings: number; duration_ms: number; error: string | null }[];
  evidence: {
    ref: string; title: string; nature: Basis; source: string; connection: string | null; query: string | null;
    location: string | null; observed_at: string; value_text: string | null; cited: boolean;
  }[];
  data_coverage: {
    sources: { name: string; kind: string; status: string; evidence_count: number; message: string; fixture: boolean }[];
    observed_evidence: number; declared_evidence: number; missing: string[];
    issues: { source: string; code: string; message: string }[];
  };
  follow_up?: FollowUp[]; nodes?: NodeStatistics[]; // Missing in reports of older versions.
  limitations: string[]; priority_criteria: Record<Priority, string>; llm_usage: Usage;
}

export interface SeriesItem { metric: string; component: string; title: string; unit: string | null; ref: string; points: Point[] }
export interface Kpi extends SeriesItem { recent: number; early: number }

export interface Overview {
  connections: { total: number; enabled: number; failing: number; environments: number };
  recent_scans: Scan[];
  latest: null | {
    scan: Scan; health: Report["health"] | null; infrastructure: Report["infrastructure_overview"] | null;
    awaiting_check: number; not_needed: number; still_present: { id: string; title: string }[];
    nodes: { name: string; status: NodeStatus; metrics: NodeMetric[] }[];
    active_findings: number; by_priority: Partial<Record<Priority, number>>; by_category: Record<string, number>;
    kpis: Kpi[]; trends: SeriesItem[];
  };
}

export interface MapNode {
  id: string; label: string; kind: "workload" | "service" | "node"; basis: Basis[]; refs: string[];
  data: { ready?: number; desired?: number; declared_replicas?: number; type?: string; findings?: number; worst?: Priority };
}
export interface MapEdge {
  source: string; target: string; kind: "depends_on" | "runs_on" | "selects"; basis: Basis[]; refs: string[];
}
export interface InfraMap { scan_id: string; nodes: MapNode[]; edges: MapEdge[] }

export interface BriefFinding {
  id: string; fingerprint: string; title: string; category: string; priority: Priority; component: string;
  previous_priority?: Priority;
}
export interface MetricChange {
  metric: string; title: string; component: string; unit: string | null; before: number | null; after: number | null;
  change: number | null; change_ratio: number | null;
}
interface WorkloadState { ready: number; desired: number; restarts: number }
export interface Comparison {
  base: Scan; target: Scan; windows_comparable: boolean; notes: string[]; new: BriefFinding[]; resolved: BriefFinding[];
  not_rechecked: BriefFinding[]; persistent: BriefFinding[]; metrics: Record<string, MetricChange[]>;
  workloads: { name: string; before: WorkloadState | null; after: WorkloadState | null }[];
}

export interface ProviderSettings {
  provider: "mock" | "openai" | "anthropic" | "ollama"; model: string | null; timeout_seconds: number;
  max_output_tokens: number; temperature: number | null; share_level: "none" | "findings" | "evidence";
}
export interface ProviderStatus {
  active: ProviderSettings & { resolved_model: string | null };
  providers: {
    provider: ProviderSettings["provider"]; label: string; configured: boolean; external: boolean;
    default_model: string | null; endpoint: string | null; requires: string | null; supports_temperature: boolean;
  }[];
}

export interface Meta {
  agents: { name: string; title: string; focus: string }[]; priorities: Record<Priority, string>; categories: string[];
}
