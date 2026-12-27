from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from conftest import BLUEPRINTS, make_spec

from app.agents.base import AgentContext
from app.connectors.series import summarize
from app.models.domain import (
    BlueprintModel,
    CollectionScope,
    ConnectionKind,
    EvidenceItem,
    Provenance,
    SourceKind,
    TaskStatus,
    WorkloadProfile,
)
from app.models.policy import AnalysisPolicy
from app.orchestration.state import BlueprintInput, ScanRequest

END = datetime(2026, 1, 1, 12, tzinfo=UTC)
START = END - timedelta(minutes=15)
_UNITS = {
    "error_ratio": "ratio",
    "cpu_saturation": "ratio",
    "memory_saturation": "ratio",
    "gpu_utilization": "ratio",
}


def series(
    metric: str, component: str, *values: float, ref: str = "", labels: dict | None = None
) -> EvidenceItem:
    """Evidence with 60 samples following the given shape."""
    count = 60
    points = [
        (START.timestamp() + i * 15, float(values[min(len(values) - 1, i * len(values) // count)]))
        for i in range(count)
    ]
    return EvidenceItem(
        ref=ref or f"E-{abs(hash((metric, component))) % 900 + 100}",
        kind="timeseries",
        resource=component,
        title=f"{metric} for {component}",
        metric=metric,
        unit=_UNITS.get(metric, "s"),
        value=points[-1][1],
        data={"stats": summarize(points, count), "points": points, "labels": labels or {}},
        observed_at=END,
        window_start=START,
        window_end=END,
        provenance=Provenance(source=SourceKind.PROMETHEUS),
    )


def item(kind: str, resource: str, data: dict[str, Any], ref: str = "E-001") -> EvidenceItem:
    return EvidenceItem(
        ref=ref,
        kind=kind,
        resource=resource,
        title=f"{kind} {resource}",
        data=data,
        observed_at=END,
        provenance=Provenance(source=SourceKind.KUBERNETES),
    )


def workload(name: str, desired: int = 2, ready: int = 2, **extra: Any) -> EvidenceItem:
    data = {
        "namespace": "demo",
        "kind": "Deployment",
        "desired": desired,
        "ready": ready,
        "restarts": 0,
        "termination_reasons": {},
        "waiting_reasons": {},
        "last_termination": None,
        "nodes": ["n1"],
        "services": [],
        "containers": [
            {
                "name": name,
                "image": "x:1",
                "cpu_limit": 1,
                "memory_limit": 1,
                "readiness_probe": True,
                "liveness_probe": True,
            }
        ],
    }
    return item("workload", f"demo/{name}", {**data, **extra}, ref=f"E-W{abs(hash(name)) % 100}")


def context(*evidence: EvidenceItem, blueprint: BlueprintModel | None = None, **extra: Any) -> AgentContext:
    defaults: dict[str, Any] = {
        "policy": AnalysisPolicy(),
        "profile": WorkloadProfile.AUTO,
        "scope": CollectionScope(start=START, end=END),
        "sources": {"prometheus", "kubernetes"},
    }
    return AgentContext(
        evidence=list(evidence), blueprint=blueprint or BlueprintModel(), **{**defaults, **extra}
    )


class RecordingSink:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, str]] = []
        self.tasks: dict[tuple[str, str], TaskStatus] = {}
        self.evidence: list[EvidenceItem] = []
        self.saved: Any = None

    async def event(self, stage: str, message: str, level: str = "info") -> None:
        self.events.append((stage, message, level))

    async def task_started(self, kind: str, name: str) -> None:
        self.tasks[kind, name] = TaskStatus.RUNNING

    async def task_finished(
        self, kind: str, name: str, status: TaskStatus, *, message: str = "", data: Any = None
    ) -> None:
        self.tasks[kind, name] = status

    async def save_evidence(self, evidence: list[EvidenceItem]) -> None:
        self.evidence = evidence

    async def save_results(self, state: Any) -> None:
        self.saved = state


def scan_request(
    server: Any = None,
    kinds: tuple[ConnectionKind, ...] = tuple(ConnectionKind),
    blueprint: bool = True,
    **extra: Any,
) -> ScanRequest:
    end = datetime.now(UTC)
    name = "kubernetes-inference-platform.yaml"
    return ScanRequest(
        **{
            "scan_id": "scan1",
            "environment_id": "env1",
            "environment_name": "Demo",
            "window_start": end - timedelta(minutes=15),
            "window_end": end,
            "connections": [make_spec(k, server) for k in kinds] if server else [],
            "blueprints": [
                BlueprintInput(
                    id="b1", filename=name, content=(BLUEPRINTS / name).read_text(encoding="utf-8")
                )
            ]
            if blueprint
            else [],
            **extra,
        }
    )
