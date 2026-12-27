"""Typed contracts shared by connectors, agents, the supervisor and the API.

Three kinds of statement are kept apart everywhere:

* evidence: what a source returned (observed) or what a blueprint declares (declared)
* finding.facts: restatements of evidence, each tied to evidence refs
* finding.inferences: conclusions drawn from facts, never presented as measured
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class SourceKind(StrEnum):
    KUBERNETES = "kubernetes"
    PROMETHEUS = "prometheus"
    GRAFANA = "grafana"
    ELASTICSEARCH = "elasticsearch"
    SPLUNK = "splunk"
    BLUEPRINT = "blueprint"


class ConnectionKind(StrEnum):
    KUBERNETES = "kubernetes"
    PROMETHEUS = "prometheus"
    GRAFANA = "grafana"
    ELASTICSEARCH = "elasticsearch"
    SPLUNK = "splunk"


class Nature(StrEnum):
    OBSERVED = "observed"
    DECLARED = "declared"


class Category(StrEnum):
    PERFORMANCE = "performance"
    NETWORK = "network"
    RELIABILITY = "reliability"
    CAPACITY = "capacity"
    AVAILABILITY = "availability"
    CONFIGURATION = "configuration"
    WORKLOAD_EFFICIENCY = "workload_efficiency"
    OBSERVABILITY = "observability"


class Priority(StrEnum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFORMATIONAL = "informational"


PRIORITY_ORDER: dict[Priority, int] = {p: i for i, p in enumerate(Priority)}


class FindingStatus(StrEnum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    CORRECTED = "corrected"  # Marked by a user. The next scan checks it.
    NOT_NEEDED = "not_needed"
    CONFIRMED = "confirmed"  # Set by a scan that looked again and did not find it.
    REOPENED = "reopened"  # Set by a scan that found it again.


# Statuses that need no work right now. Everything else counts as active.
SETTLED_STATUSES = (FindingStatus.CORRECTED, FindingStatus.NOT_NEEDED, FindingStatus.CONFIRMED)


class FollowUpOutcome(StrEnum):
    STILL_PRESENT = "still_present"
    RETURNED = "returned"
    MORE_URGENT = "more_urgent"
    CONFIRMED = "confirmed"
    NOT_CHECKED = "not_checked"
    STILL_NOT_NEEDED = "still_not_needed"
    GONE = "gone"
    KNOWN = "known"


class WorkloadProfile(StrEnum):
    AUTO = "auto"
    LLM_INFERENCE = "llm_inference"
    VIDEO_STREAMING = "video_streaming"
    MICROSERVICES = "microservices"
    DATA_PROCESSING = "data_processing"
    GENERAL = "general"


class ScanStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"


TERMINAL_STATUSES = {ScanStatus.COMPLETED, ScanStatus.PARTIAL, ScanStatus.FAILED, ScanStatus.CANCELLED}


class TaskStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"
    CANCELLED = "cancelled"


class AgentName(StrEnum):
    BLUEPRINT = "blueprint"
    KUBERNETES = "kubernetes_operations"
    METRICS = "metrics"
    NETWORK = "network_performance"
    LOGS = "logs"
    RELIABILITY = "reliability_capacity"
    WORKLOAD = "workload_specialist"

    @property
    def label(self) -> str:
        return "reliability and capacity" if self is AgentName.RELIABILITY else self.value.replace("_", " ")


class Provenance(BaseModel):
    """Where a piece of evidence came from, precise enough to repeat the lookup."""

    source: SourceKind
    connection_id: str | None = None
    connection_name: str | None = None
    query: str | None = None
    location: str | None = None
    fixture: bool = False
    assumptions: list[str] = Field(default_factory=list)


class EvidenceItem(BaseModel):
    ref: str = ""  # Assigned by the supervisor (E-001, E-002, ...); unique within a scan.
    kind: str
    resource: str
    title: str
    nature: Nature = Nature.OBSERVED
    metric: str | None = None
    unit: str | None = None
    value: float | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    observed_at: datetime
    window_start: datetime | None = None
    window_end: datetime | None = None
    provenance: Provenance

    @property
    def component(self) -> str:
        """Short name used to correlate a resource across sources."""
        return self.resource.rsplit("/", 1)[-1]


class CollectionIssue(BaseModel):
    source: str
    code: str
    message: str
    retryable: bool = False


class CollectionScope(BaseModel):
    start: datetime
    end: datetime
    step_seconds: int = 15
    max_items: int = 500
    max_log_records: int = 1000

    @property
    def window_seconds(self) -> int:
        return max(1, int((self.end - self.start).total_seconds()))


class CollectionResult(BaseModel):
    evidence: list[EvidenceItem] = Field(default_factory=list)
    issues: list[CollectionIssue] = Field(default_factory=list)
    missing_metrics: list[str] = Field(default_factory=list)


class ConnectionTest(BaseModel):
    ok: bool
    message: str
    latency_ms: float | None = None
    details: dict[str, Any] = Field(default_factory=dict)


# --- Blueprint model ---------------------------------------------------------


class ContainerSpec(BaseModel):
    name: str
    image: str | None = None
    cpu_request: float | None = None
    cpu_limit: float | None = None
    memory_request: float | None = None
    memory_limit: float | None = None
    readiness_probe: bool | None = None
    liveness_probe: bool | None = None


class BlueprintComponent(BaseModel):
    name: str
    kind: str
    namespace: str | None = None
    role: Literal["workload", "service", "storage", "node", "other"] = "workload"
    replicas: int | None = None
    containers: list[ContainerSpec] = Field(default_factory=list)
    storage: list[str] = Field(default_factory=list)
    ports: list[str] = Field(default_factory=list)
    autoscaling: dict[str, Any] | None = None
    restart_policy: str | None = None
    selector: dict[str, str] = Field(default_factory=dict)
    source: str = ""
    evidence_ref: str | None = None


class BlueprintEdge(BaseModel):
    source: str
    target: str
    kind: str = "depends_on"
    declared_in: str = ""


class BlueprintModel(BaseModel):
    components: list[BlueprintComponent] = Field(default_factory=list)
    edges: list[BlueprintEdge] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    documents: list[str] = Field(default_factory=list)

    def workloads(self) -> list[BlueprintComponent]:
        return [c for c in self.components if c.role == "workload"]


# --- Agent output ------------------------------------------------------------


class Remediation(BaseModel):
    """How to correct a finding. Shown to people, never executed."""

    steps: list[str]
    example: str | None = None  # Manifest fragment
    example_notes: list[str] = Field(default_factory=list)
    commands: list[str] = Field(default_factory=list)  # Read-only checks
    optimization: str | None = None
    verify: str


class Finding(BaseModel):
    issue: str  # Stable rule code, e.g. "latency_above_objective".
    agent: AgentName
    category: Category
    title: str
    description: str
    impact: str
    priority: Priority
    confidence: float = Field(ge=0, le=1)
    resource: str
    evidence_refs: list[str] = Field(default_factory=list)
    facts: list[str] = Field(default_factory=list)
    inferences: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    recommended_action: str
    remediation: Remediation | None = None  # Added by the supervisor.
    observed_from: datetime | None = None
    observed_to: datetime | None = None
    contributing_agents: list[AgentName] = Field(default_factory=list)

    @property
    def component(self) -> str:
        return self.resource.rsplit("/", 1)[-1]

    @property
    def fingerprint(self) -> str:
        """Identity across scans: same rule on the same component."""
        return f"{self.issue}:{self.component}"


class FindingMark(BaseModel):
    """What a user said about a finding, kept per environment so that the next scan can check it."""

    fingerprint: str
    title: str
    status: FindingStatus  # What the user chose: acknowledged, corrected or not_needed
    state: FindingStatus  # Where it stands after the scans since then
    priority: Priority
    agent: AgentName
    note: str = ""
    marked_at: datetime
    basis: list[dict[str, str | None]] = Field(default_factory=list)
    outcome: FollowUpOutcome | None = None


class FollowUp(BaseModel):
    """What a scan found out about one mark."""

    fingerprint: str
    title: str
    component: str
    marked_as: FindingStatus
    marked_at: datetime
    note: str
    outcome: FollowUpOutcome
    status: FindingStatus  # The status after this scan.
    message: str


class Hypothesis(BaseModel):
    """An LLM-written inference. Discarded unless every ref and number checks out."""

    model_config = ConfigDict(extra="forbid")
    statement: str
    evidence_refs: list[str]


class AgentInterpretation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: str
    hypotheses: list[Hypothesis]


class LLMUsage(BaseModel):
    provider: str = "mock"
    model: str = "deterministic"
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float | None = None  # None means the price is unknown, not zero.

    def merged(self, other: LLMUsage) -> LLMUsage:
        if self.calls == 0:
            return other
        if other.calls == 0:
            return self
        cost = None if self.cost_usd is None or other.cost_usd is None else self.cost_usd + other.cost_usd
        return LLMUsage(
            provider=other.provider,
            model=other.model,
            calls=self.calls + other.calls,
            input_tokens=self.input_tokens + other.input_tokens,
            output_tokens=self.output_tokens + other.output_tokens,
            cost_usd=cost,
        )


class AgentOutput(BaseModel):
    agent: AgentName
    status: TaskStatus = TaskStatus.SUCCEEDED
    summary: str = ""
    findings: list[Finding] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    missing_data: list[str] = Field(default_factory=list)
    highlights: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    usage: LLMUsage = Field(default_factory=LLMUsage)
    error: str | None = None
    attempts: int = 1
    duration_ms: int = 0


class Conflict(BaseModel):
    component: str
    statement: str
    evidence_refs: list[str]


class Correlation(BaseModel):
    components: list[str]
    statement: str
    finding_fingerprints: list[str]
    evidence_refs: list[str]
    confidence: float


class ReportNarrative(BaseModel):
    model_config = ConfigDict(extra="forbid")
    executive_summary: str
    key_risks: list[str]
