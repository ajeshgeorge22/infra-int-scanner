"""Thresholds and the single definition of what each priority means.

Defaults can be overridden globally (ANALYSIS_POLICY_FILE) or per environment (policy overrides).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.domain import Priority

PRIORITY_CRITERIA: dict[Priority, str] = {
    Priority.CRITICAL: "Users are losing service now: no ready replicas, or at least a quarter of requests fail.",
    Priority.HIGH: "Users are measurably affected now, or a resource is close enough to its limit that "
    "failure is likely without action.",
    Priority.MEDIUM: "A degradation or resilience gap that would affect users if load grew or one instance failed.",
    Priority.LOW: "A configuration or hygiene gap with no measured effect in this scan.",
    Priority.INFORMATIONAL: "Context or missing telemetry. No action is needed for service health.",
}


class Band(BaseModel):
    model_config = ConfigDict(extra="forbid")
    medium: float
    high: float
    critical: float | None = None

    @model_validator(mode="after")
    def _ordered(self) -> Band:
        if self.high < self.medium or (self.critical is not None and self.critical < self.high):
            raise ValueError("thresholds must increase from medium to high to critical")
        return self

    def classify(self, value: float) -> Priority | None:
        if self.critical is not None and value >= self.critical:
            return Priority.CRITICAL
        if value >= self.high:
            return Priority.HIGH
        if value >= self.medium:
            return Priority.MEDIUM
        return None


def _band(medium: float, high: float, critical: float | None = None) -> Band:
    return Band(medium=medium, high=high, critical=critical)


class AnalysisPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid")

    error_ratio: Band = _band(0.01, 0.05, 0.25)
    saturation: Band = _band(0.75, 0.90)
    disk: Band = _band(0.80, 0.90)
    packet_loss: Band = _band(0.001, 0.01)
    connection_error_rate: Band = _band(0.05, 1.0)
    queue_depth: Band = _band(5, 20)
    restarts: Band = _band(3, 10)
    rebuffer_ratio: Band = _band(0.01, 0.05)
    playback_error_ratio: Band = _band(0.01, 0.05)
    log_errors_per_minute: Band = _band(2, 20)

    # Latency objectives in seconds. A breach is medium; `latency_high_multiple` times the objective is high.
    latency_p95_objective: float = Field(1.0, gt=0)
    latency_objective_by_component: dict[str, float] = Field(default_factory=dict)
    upstream_latency_p95_objective: float = Field(1.0, gt=0)
    ttft_p95_objective: float = Field(1.0, gt=0)
    startup_delay_p95_objective: float = Field(3.0, gt=0)
    segment_latency_p95_objective: float = Field(1.0, gt=0)
    latency_high_multiple: float = Field(2.0, gt=1)

    # A threshold counts as breached when the recent average crosses it, or this share of samples does.
    breach_fraction: float = Field(0.2, gt=0, le=1)
    # Late-window average divided by early-window average that counts as a trend.
    trend_ratio: float = Field(1.5, gt=1)
    min_samples: int = Field(4, ge=1)
    low_gpu_utilization: float = Field(0.30, ge=0, le=1)
    node_request_ratio: Band = _band(0.85, 0.95)

    def latency_priority(self, value: float, objective: float) -> Priority | None:
        return _band(objective, objective * self.latency_high_multiple).classify(value)

    def merged(self, overrides: dict | None) -> AnalysisPolicy:
        if not overrides:
            return self
        return AnalysisPolicy.model_validate({**self.model_dump(), **overrides})
