from __future__ import annotations

import operator
from datetime import datetime
from typing import Annotated, Any, Protocol, TypedDict

from pydantic import BaseModel, Field

from app.connectors.base import ConnectionSpec
from app.llm.factory import ShareLevel
from app.models.domain import (
    AgentName,
    AgentOutput,
    BlueprintModel,
    CollectionIssue,
    Conflict,
    Correlation,
    EvidenceItem,
    Finding,
    FindingMark,
    FollowUp,
    Priority,
    TaskStatus,
    WorkloadProfile,
)
from app.models.policy import AnalysisPolicy


class BlueprintInput(BaseModel):
    id: str
    filename: str
    content: str


class ScanRequest(BaseModel):
    """A fully resolved scan. The graph never reads the database for its inputs."""

    model_config = {"arbitrary_types_allowed": True}

    scan_id: str
    environment_id: str
    environment_name: str
    window_start: datetime
    window_end: datetime
    profile: WorkloadProfile = WorkloadProfile.AUTO
    connections: list[ConnectionSpec] = Field(default_factory=list)
    blueprints: list[BlueprintInput] = Field(default_factory=list)
    agents: list[AgentName] = Field(default_factory=lambda: list(AgentName))
    policy: AnalysisPolicy = Field(default_factory=AnalysisPolicy)
    share_level: ShareLevel = "findings"
    marks: list[FindingMark] = Field(default_factory=list)


class Recommendation(BaseModel):
    title: str
    action: str
    rationale: str
    priority: Priority
    resources: list[str]
    finding_fingerprints: list[str]


class SourceReport(BaseModel):
    connection_id: str
    name: str
    kind: str
    status: TaskStatus
    evidence_count: int = 0
    message: str = ""
    fixture: bool = False


class ScanState(TypedDict, total=False):
    request: ScanRequest
    blueprint: BlueprintModel
    evidence: list[EvidenceItem]
    sources: list[SourceReport]
    issues: list[CollectionIssue]
    missing_metrics: list[str]
    plan: list[AgentName]
    skipped: dict[str, str]
    outputs: Annotated[list[AgentOutput], operator.add]  # Parallel agents append here.
    findings: list[Finding]
    conflicts: list[Conflict]
    correlations: list[Correlation]
    recommendations: list[Recommendation]
    validation_notes: list[str]
    follow_ups: list[FollowUp]
    report: dict[str, Any]
    error: str


class AgentTaskState(TypedDict):
    """Input for one fanned-out agent run."""

    agent: AgentName
    request: ScanRequest
    blueprint: BlueprintModel
    evidence: list[EvidenceItem]
    sources: list[SourceReport]
    missing_metrics: list[str]


class ScanSink(Protocol):
    """Where progress and results go: the database in production, a recorder in tests."""

    async def event(self, stage: str, message: str, level: str = "info") -> None: ...
    async def task_started(self, kind: str, name: str) -> None: ...
    async def task_finished(
        self,
        kind: str,
        name: str,
        status: TaskStatus,
        *,
        message: str = "",
        data: dict[str, Any] | None = None,
    ) -> None: ...
    async def save_evidence(self, evidence: list[EvidenceItem]) -> None: ...
    async def save_results(self, state: ScanState) -> None: ...
