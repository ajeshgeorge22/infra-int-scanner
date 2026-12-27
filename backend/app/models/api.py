"""Request and response bodies."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.domain import AgentName, ConnectionKind, Remediation, WorkloadProfile
from app.models.policy import AnalysisPolicy


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class EnvironmentIn(_In):
    name: str = Field(min_length=1, max_length=100)
    description: str = Field("", max_length=1000)
    policy_overrides: dict[str, Any] = Field(default_factory=dict)

    @field_validator("policy_overrides")
    @classmethod
    def _valid_policy(cls, value: dict[str, Any]) -> dict[str, Any]:
        AnalysisPolicy().merged(value)
        return value


class EnvironmentOut(_Out):
    id: str
    name: str
    description: str
    policy_overrides: dict[str, Any]
    created_at: datetime
    connection_count: int = 0


class ConnectionIn(_In):
    environment_id: str
    name: str = Field(min_length=1, max_length=100)
    kind: ConnectionKind
    config: dict[str, Any]
    secrets: dict[str, str] = Field(default_factory=dict)
    enabled: bool = True


class ConnectionPatch(_In):
    name: str | None = Field(None, min_length=1, max_length=100)
    config: dict[str, Any] | None = None
    secrets: dict[str, str] | None = Field(
        None, description="Replaces the given fields. An empty string removes one."
    )
    enabled: bool | None = None


class ConnectionOut(_Out):
    id: str
    environment_id: str
    name: str
    kind: ConnectionKind
    config: dict[str, Any]
    secrets: dict[str, str]  # Always masked.
    enabled: bool
    last_test_ok: bool | None
    last_test_message: str | None
    last_test_at: datetime | None
    last_collected_at: datetime | None
    updated_at: datetime


class BlueprintOut(_Out):
    id: str
    filename: str
    format: str
    summary: dict[str, Any]
    created_at: datetime


class ScanIn(_In):
    environment_id: str
    connection_ids: list[str] | None = Field(None, description="Defaults to every enabled connection.")
    blueprint_ids: list[str] = Field(default_factory=list)
    agents: list[AgentName] | None = Field(None, min_length=1)
    profile: WorkloadProfile = WorkloadProfile.AUTO
    time_range_minutes: int = Field(15, ge=1)
    window_end: datetime | None = Field(None, description="Defaults to now. Must include a UTC offset.")

    @model_validator(mode="after")
    def _aware(self) -> ScanIn:
        if self.window_end is not None and self.window_end.tzinfo is None:
            raise ValueError("window_end must include a UTC offset")
        return self


class TaskOut(_Out):
    kind: str
    name: str
    status: str
    message: str
    data: dict[str, Any]
    started_at: datetime | None
    finished_at: datetime | None


class EventOut(_Out):
    id: int
    stage: str
    level: str
    message: str
    created_at: datetime


class ScanOut(_Out):
    id: str
    environment_id: str
    environment_name: str
    status: str
    params: dict[str, Any]
    window_start: datetime
    window_end: datetime
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    duration_seconds: float | None
    cancel_requested: bool
    error: str | None
    health: str | None
    finding_counts: dict[str, int]
    usage: dict[str, Any]
    fixture_data: bool
    has_report: bool


class ScanDetail(ScanOut):
    tasks: list[TaskOut]
    events: list[EventOut]


class FindingOut(BaseModel):
    id: str
    scan_id: str
    environment_id: str
    environment_name: str
    number: str
    fingerprint: str
    issue: str
    agent: str
    category: str
    title: str
    description: str
    impact: str
    priority: str
    confidence: float
    resource: str
    component: str
    evidence_refs: list[str]
    facts: list[str]
    inferences: list[str]
    limitations: list[str]
    contributing_agents: list[str]
    recommended_action: str
    observed_from: datetime | None
    observed_to: datetime | None
    status: str
    remediation: Remediation | None  # Missing in scans made before guides existed.
    mark: dict[str, Any] | None  # What a user said, and what the next scan found out
    created_at: datetime


class FindingPatch(_In):
    status: Literal["open", "acknowledged", "corrected", "not_needed"]
    note: str = Field("", max_length=500)


class EvidenceOut(_Out):
    ref: str
    kind: str
    resource: str
    title: str
    nature: str
    metric: str | None
    unit: str | None
    value: float | None
    data: dict[str, Any]
    provenance: dict[str, Any]
    observed_at: datetime
    window_start: datetime | None
    window_end: datetime | None


class Page[T](BaseModel):
    items: list[T]
    total: int


class ErrorBody(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)
    request_id: str | None = None


class ErrorOut(BaseModel):
    error: ErrorBody
