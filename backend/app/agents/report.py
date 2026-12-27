"""Report Generation Agent: assembles the report from verified results and asks the LLM only for the narrative."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.agents.base import fmt, stat
from app.llm.base import LLMError, LLMProvider, LLMTask
from app.llm.grounding import ungrounded_numbers, unknown_refs
from app.models.domain import (
    AgentName,
    Category,
    EvidenceItem,
    Finding,
    FollowUpOutcome,
    LLMUsage,
    Nature,
    Priority,
    ReportNarrative,
    TaskStatus,
)
from app.models.policy import PRIORITY_CRITERIA
from app.models.quantity import plural
from app.orchestration.aggregate import health_status, relationship_edges
from app.orchestration.nodes import node_statistics
from app.orchestration.state import ScanState

SCHEMA_VERSION = "1.1"
_SECTIONS: tuple[tuple[str, str, tuple[Category, ...], tuple[str, ...], AgentName], ...] = (
    (
        "performance",
        "Performance analysis",
        (Category.PERFORMANCE,),
        ("request_rate", "error_ratio", "latency_p50", "latency_p95", "latency_p99"),
        AgentName.METRICS,
    ),
    (
        "network",
        "Network analysis",
        (Category.NETWORK,),
        (
            "network_receive",
            "network_transmit",
            "upstream_latency_p95",
            "connection_errors",
            "packet_drop_ratio",
            "tcp_retransmit_ratio",
            "bandwidth_capacity",
        ),
        AgentName.NETWORK,
    ),
    (
        "reliability",
        "Reliability analysis",
        (Category.RELIABILITY, Category.AVAILABILITY),
        ("targets_up", "targets_total", "container_restarts"),
        AgentName.RELIABILITY,
    ),
    (
        "capacity",
        "Capacity analysis",
        (Category.CAPACITY,),
        (
            "cpu_saturation",
            "memory_saturation",
            "queue_depth",
            "concurrency",
            "node_cpu_utilization",
            "node_memory_utilization",
            "node_disk_utilization",
        ),
        AgentName.RELIABILITY,
    ),
    (
        "workload",
        "Workload-specific analysis",
        (Category.WORKLOAD_EFFICIENCY,),
        (
            "ttft_p95",
            "tokens_per_second",
            "inference_latency_p95",
            "batch_size",
            "gpu_utilization",
            "gpu_memory_utilization",
            "startup_delay_p95",
            "rebuffer_ratio",
            "playback_error_ratio",
            "segment_latency_p95",
            "cdn_throughput",
            "concurrent_sessions",
            "consumer_lag",
            "job_failures",
        ),
        AgentName.WORKLOAD,
    ),
    (
        "configuration",
        "Configuration and observability",
        (Category.CONFIGURATION, Category.OBSERVABILITY),
        (),
        AgentName.BLUEPRINT,
    ),
)


def _summary(state: ScanState, health: dict[str, str]) -> str:
    findings = state["findings"]
    request = state["request"]
    minutes = round((request.window_end - request.window_start).total_seconds() / 60)
    text = f"{request.environment_name} was scanned over {minutes} minutes. "
    if health["status"] == "unknown":
        text += (
            "Only declared configuration was available, so this report says nothing about current health. "
        )
    if not findings:
        return (
            text + "No findings were raised from the data that was collected. " + _marks_summary(state)
        ).strip()
    counts = ", ".join(f"{n} {p.value}" for p in Priority if (n := sum(f.priority == p for f in findings)))
    text += f"The scan raised {plural(len(findings), 'finding')}: {counts}. "
    urgent = [f for f in findings if f.priority in (Priority.CRITICAL, Priority.HIGH)]
    if urgent:
        text += "Most urgent: " + "; ".join(f.title for f in urgent[:3]) + ". "
    text += _marks_summary(state)
    if state["correlations"]:
        text += state["correlations"][0].statement
    elif not urgent:
        text += "Nothing needs immediate action."
    return text.strip()


def _marks_summary(state: ScanState) -> str:
    """What became of the findings that a user marked as corrected."""
    follow_ups = state.get("follow_ups", [])
    back = [
        f.title for f in follow_ups if f.outcome in (FollowUpOutcome.STILL_PRESENT, FollowUpOutcome.RETURNED)
    ]
    fixed = sum(f.outcome == FollowUpOutcome.CONFIRMED for f in follow_ups)
    text = ""
    if back:
        text += f"Still present although marked as corrected: {'; '.join(back[:3])}"
        text += f" and {len(back) - 3} more. " if len(back) > 3 else ". "
    if fixed:
        text += f"{plural(fixed, 'correction')} {'was' if fixed == 1 else 'were'} confirmed. "
    return text


async def write_narrative(
    state: ScanState, health: dict[str, str], llm: LLMProvider
) -> tuple[ReportNarrative, str, LLMUsage, list[str]]:
    findings = state["findings"]
    fallback = ReportNarrative(
        executive_summary=_summary(state, health),
        key_risks=[f.title for f in findings if f.priority in (Priority.CRITICAL, Priority.HIGH)][:5],
    )
    payload: dict[str, Any] = {
        "environment": state["request"].environment_name,
        "health": health,
        "deterministic_summary": fallback.executive_summary,
        "finding_count": len(findings),
        "findings": [
            {
                "title": f.title,
                "priority": f.priority.value,
                "resource": f.component,
                "facts": f.facts[:3],
                "impact": f.impact,
                "evidence_refs": f.evidence_refs,
            }
            for f in findings[:15]
        ],
        "correlations": [c.statement for c in state["correlations"]],
        "conflicts": [c.statement for c in state["conflicts"]],
        "missing_data": sorted({m for o in state["outputs"] for m in o.missing_data})[:20],
    }
    task = LLMTask(
        name="report_narrative",
        instructions="Write the executive summary of this report in three to five sentences for an engineering lead: "
        "overall state, the most urgent problems, how they may relate, and what is unknown. Then list up to five key "
        "risks, one short sentence each.",
        payload=payload,
    )
    try:
        narrative, usage = await llm.generate(task, ReportNarrative)
    except LLMError as exc:
        return (
            fallback,
            "deterministic",
            LLMUsage(provider=llm.name, model=llm.model),
            [f"The LLM narrative was unavailable: {exc.message}"],
        )
    text = " ".join([narrative.executive_summary, *narrative.key_risks])
    valid = {e.ref for e in state["evidence"]}
    if ungrounded_numbers(text, payload) or unknown_refs([], text, valid):
        return (
            fallback,
            "deterministic",
            usage,
            ["The LLM narrative was discarded because it contained figures or refs not in the data."],
        )
    return narrative, llm.name, usage, []


def _measurement(item: EvidenceItem) -> dict[str, Any]:
    return {
        "ref": item.ref,
        "title": item.title,
        "metric": item.metric,
        "component": item.component,
        "unit": item.unit,
        "recent": stat(item, "recent_avg"),
        "max": stat(item, "max"),
        "avg": stat(item, "avg"),
        "recent_text": fmt(stat(item, "recent_avg"), item.unit),
        "max_text": fmt(stat(item, "max"), item.unit),
        "samples": stat(item, "samples"),
    }


def _finding(finding: Finding, number: int) -> dict[str, Any]:
    return {
        "id": f"F-{number:03d}",
        "fingerprint": finding.fingerprint,
        "component": finding.component,
        **finding.model_dump(mode="json"),
    }


async def build_report(state: ScanState, llm: LLMProvider) -> dict[str, Any]:
    request, evidence, findings = state["request"], state["evidence"], state["findings"]
    blueprint, outputs = state["blueprint"], state["outputs"]
    health = health_status(findings, evidence)
    narrative, source, usage, notes = await write_narrative(state, health, llm)
    numbered = [_finding(f, i) for i, f in enumerate(findings, 1)]
    ids = {f["fingerprint"]: f["id"] for f in numbered}
    by_agent = {o.agent: o for o in outputs}
    workloads = [e for e in evidence if e.kind == "workload"]
    series = [e for e in evidence if e.kind == "timeseries"]
    running = {w.component for w in workloads}
    seen = running | {e.component for e in series if not e.resource.startswith("node/")}
    declared = {c.name for c in blueprint.workloads()}
    edges = relationship_edges(blueprint, evidence)
    for output in outputs:
        usage = output.usage.merged(usage)

    sections = []
    for key, title, categories, metrics, agent in _SECTIONS:
        measurements = [_measurement(e) for e in series if e.metric in metrics]
        shown = {m["ref"] for m in measurements}
        related = [
            f["id"] for f in numbered if f["category"] in categories or shown.intersection(f["evidence_refs"])
        ]
        result = by_agent.get(agent)
        if related:
            text = f"{plural(len(related), 'finding')} in this area."
        elif measurements:
            text = "No finding cites the measurements below."
        elif result and result.status == TaskStatus.FAILED:
            text = f"This area was not analyzed because the {agent.label} agent failed."
        else:
            text = "No data was available for this area, so it was not assessed."
        sections.append(
            {"key": key, "title": title, "summary": text, "findings": related, "measurements": measurements}
        )

    cited = {r for f in findings for r in f.evidence_refs} | {
        r for c in state["correlations"] for r in c.evidence_refs
    }
    limitations = [
        "Findings describe the scan window only. A short window can miss periodic problems.",
        "Relationships between findings are inferred from declared or observed dependencies and shared timing. They are "
        "not proof of cause.",
        *[
            f"{o.agent.label.capitalize()} agent failed: {o.error}"
            for o in outputs
            if o.status == TaskStatus.FAILED
        ],
        *[
            f"{AgentName(name).label.capitalize()} agent was skipped: {reason}"
            for name, reason in state["skipped"].items()
        ],
        *notes,
        *state["validation_notes"],
        *[w for o in outputs for w in o.warnings],
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(UTC).isoformat(),
        "scan": {
            "id": request.scan_id,
            "environment": request.environment_name,
            "window_start": request.window_start.isoformat(),
            "window_end": request.window_end.isoformat(),
            "blueprints": [b.filename for b in request.blueprints],
            "fixture_data": any(e.provenance.fixture for e in evidence),
        },
        "health": health,
        "executive_summary": narrative.executive_summary,
        "key_risks": narrative.key_risks,
        "narrative_source": source,
        "infrastructure_overview": {
            "workloads": len(seen) or None,
            "services": sum(e.kind == "service" for e in evidence) or None,
            "nodes": len(
                {e.component for e in evidence if e.kind == "node" or e.resource.startswith("node/")}
            )
            or None,
            "dashboards": [
                {"title": e.data["title"], "url": e.data["url"]} for e in evidence if e.kind == "dashboard"
            ],
        },
        "observed_architecture": {
            "components": sorted(seen),
            "workloads": [
                {
                    "name": w.component,
                    "kind": w.data["kind"],
                    "namespace": w.data["namespace"],
                    "desired": w.data["desired"],
                    "ready": w.data["ready"],
                    "restarts": w.data["restarts"],
                    "ref": w.ref,
                }
                for w in workloads
            ],
            "relationships": [
                {
                    "source": e.source,
                    "target": e.target,
                    "kind": e.kind,
                    "nature": nature.value,
                    "evidence_refs": refs,
                }
                for e, nature, refs in edges
            ],
        },
        "blueprint_comparison": {
            "available": bool(blueprint.documents),
            "documents": blueprint.documents,
            "matched": sorted(declared & seen),
            "declared_not_observed": sorted(declared - seen),
            "observed_not_declared": sorted(seen - declared) if declared else [],
            "drift_findings": [
                f["id"]
                for f in numbered
                if f["issue"] in ("configuration_drift", "declared_workload_missing")
            ],
            "warnings": blueprint.warnings,
        },
        "follow_up": [
            {**f.model_dump(mode="json"), "finding": ids.get(f.fingerprint)}
            for f in state.get("follow_ups", [])
        ],
        "nodes": node_statistics(evidence, findings, ids, request.policy),
        "sections": sections,
        "findings": numbered,
        "recommendations": [
            {
                **r.model_dump(mode="json", exclude={"finding_fingerprints"}),
                "findings": [ids[f] for f in r.finding_fingerprints if f in ids],
            }
            for r in state["recommendations"]
        ],
        "correlations": [
            {
                **c.model_dump(mode="json", exclude={"finding_fingerprints"}),
                "findings": [ids[f] for f in c.finding_fingerprints if f in ids],
            }
            for c in state["correlations"]
        ],
        "conflicts": [c.model_dump(mode="json") for c in state["conflicts"]],
        "hypotheses": [{"agent": o.agent.value, **h.model_dump()} for o in outputs for h in o.hypotheses],
        "agents": [
            {
                "agent": o.agent.value,
                "status": o.status.value,
                "summary": o.summary,
                "findings": len(o.findings),
                "duration_ms": o.duration_ms,
                "attempts": o.attempts,
                "error": o.error,
                "highlights": o.highlights,
            }
            for o in outputs
        ],
        "evidence": [
            {
                "ref": e.ref,
                "title": e.title,
                "resource": e.resource,
                "nature": e.nature.value,
                "source": e.provenance.source.value,
                "connection": e.provenance.connection_name,
                "query": e.provenance.query,
                "location": e.provenance.location,
                "observed_at": e.observed_at.isoformat(),
                "value": e.value,
                "unit": e.unit,
                "value_text": fmt(e.value, e.unit) if e.value is not None else None,
                "fixture": e.provenance.fixture,
                "cited": e.ref in cited,
            }
            for e in evidence
        ],
        "data_coverage": {
            "sources": [s.model_dump(mode="json") for s in state["sources"]],
            "observed_evidence": sum(e.nature == Nature.OBSERVED for e in evidence),
            "declared_evidence": sum(e.nature == Nature.DECLARED for e in evidence),
            "missing": sorted({m for o in outputs for m in o.missing_data}),
            "issues": [i.model_dump(mode="json") for i in state["issues"]],
        },
        "limitations": list(dict.fromkeys(limitations)),
        "priority_criteria": {p.value: text for p, text in PRIORITY_CRITERIA.items()},
        "llm_usage": usage.model_dump(),
    }
