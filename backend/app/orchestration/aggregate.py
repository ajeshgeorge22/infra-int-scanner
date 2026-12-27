"""Supervisor logic that combines agent results. Pure functions, no I/O and no LLM."""

from __future__ import annotations

from collections import defaultdict

from app.agents.base import stat
from app.models.domain import (
    PRIORITY_ORDER,
    BlueprintEdge,
    BlueprintModel,
    Category,
    Conflict,
    Correlation,
    EvidenceItem,
    Finding,
    Nature,
    Priority,
)
from app.models.quantity import plural
from app.orchestration.state import Recommendation

_SYMPTOM_CATEGORIES = {
    Category.PERFORMANCE,
    Category.NETWORK,
    Category.RELIABILITY,
    Category.CAPACITY,
    Category.AVAILABILITY,
    Category.WORKLOAD_EFFICIENCY,
}


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def merge_findings(findings: list[Finding]) -> list[Finding]:
    """Combine findings from different agents about the same issue on the same component."""
    grouped: dict[str, list[Finding]] = defaultdict(list)
    for finding in findings:
        grouped[finding.fingerprint].append(finding)
    merged = []
    for group in grouped.values():
        # Observed state outranks declared state when choosing the wording.
        group.sort(key=lambda f: (PRIORITY_ORDER[f.priority], -f.confidence))
        lead = group[0].model_copy(deep=True)
        for other in group[1:]:
            lead.evidence_refs = _unique(lead.evidence_refs + other.evidence_refs)
            lead.facts = _unique(lead.facts + other.facts)
            lead.inferences = _unique(lead.inferences + other.inferences)
            lead.limitations = _unique(lead.limitations + other.limitations)
            lead.contributing_agents = list(
                dict.fromkeys(lead.contributing_agents + other.contributing_agents)
            )
            lead.observed_from = min(filter(None, (lead.observed_from, other.observed_from)), default=None)
            lead.observed_to = max(filter(None, (lead.observed_to, other.observed_to)), default=None)
        merged.append(lead)
    return sort_findings(merged)


def sort_findings(findings: list[Finding]) -> list[Finding]:
    return sorted(findings, key=lambda f: (PRIORITY_ORDER[f.priority], -f.confidence, f.component, f.issue))


def validate_findings(
    findings: list[Finding], evidence: list[EvidenceItem]
) -> tuple[list[Finding], list[str]]:
    """Drop evidence refs that do not exist, then drop findings left without evidence."""
    valid = {e.ref for e in evidence}
    kept, notes = [], []
    for finding in findings:
        refs = [r for r in finding.evidence_refs if r in valid]
        if not refs:
            notes.append(f"Dropped '{finding.title}' because no evidence supports it.")
            continue
        if len(refs) != len(finding.evidence_refs):
            notes.append(f"Removed unknown evidence references from '{finding.title}'.")
        kept.append(finding.model_copy(update={"evidence_refs": refs}))
    return kept, notes


def find_conflicts(evidence: list[EvidenceItem]) -> list[Conflict]:
    """Places where two sources disagree about the same component."""
    conflicts = []
    series = {(e.metric, e.component): e for e in evidence if e.kind == "timeseries"}
    for item in evidence:
        name = item.component
        if item.kind == "workload":
            up, total = series.get(("targets_up", name)), series.get(("targets_total", name))
            if (
                up
                and total
                and item.data["ready"] >= item.data["desired"] > 0
                and stat(up, "last") < stat(total, "last")
            ):
                conflicts.append(
                    Conflict(
                        component=name,
                        evidence_refs=[item.ref, up.ref, total.ref],
                        statement=f"Kubernetes reports every replica of {name} ready, but Prometheus reached only "
                        f"{stat(up, 'last'):.0f} of {stat(total, 'last'):.0f} instances. The scrape path may be at fault.",
                    )
                )
        if item.kind == "log_summary" and item.data["levels"].get("error", 0) >= 10:
            errors = series.get(("error_ratio", name))
            if errors and stat(errors, "max") == 0:
                conflicts.append(
                    Conflict(
                        component=name,
                        evidence_refs=[item.ref, errors.ref],
                        statement=f"{name} logged {item.data['levels']['error']} errors, but its metrics show no failed "
                        "requests. The errors may be handled, or the metric may not count them.",
                    )
                )
    return conflicts


def apply_conflicts(findings: list[Finding], conflicts: list[Conflict]) -> list[Finding]:
    """Lower confidence in findings that rest on evidence another source contradicts."""
    result = []
    for finding in findings:
        clash = next((c for c in conflicts if set(c.evidence_refs) & set(finding.evidence_refs)), None)
        if clash:
            finding = finding.model_copy(
                update={
                    "confidence": round(min(finding.confidence, 0.5), 2),
                    "limitations": _unique(
                        [*finding.limitations, f"Conflicting observation: {clash.statement}"]
                    ),
                }
            )
        result.append(finding)
    return result


def relationship_edges(
    blueprint: BlueprintModel, evidence: list[EvidenceItem]
) -> list[tuple[BlueprintEdge, Nature, list[str]]]:
    """Dependencies declared in blueprints and those seen in telemetry, kept distinguishable."""
    edges: dict[tuple[str, str, Nature], tuple[BlueprintEdge, Nature, list[str]]] = {}
    declared_refs = {e.resource: e.ref for e in evidence if e.kind == "declared_dependencies"}
    for edge in blueprint.edges:
        refs = [declared_refs[edge.source]] if edge.source in declared_refs else []
        edges.setdefault((edge.source, edge.target, Nature.DECLARED), (edge, Nature.DECLARED, refs))
    for item in evidence:
        upstream = item.data.get("labels", {}).get("upstream") if item.kind == "timeseries" else None
        if upstream:
            edge = BlueprintEdge(
                source=item.component, target=upstream, kind="calls", declared_in="telemetry"
            )
            edges.setdefault((edge.source, edge.target, Nature.OBSERVED), (edge, Nature.OBSERVED, [item.ref]))
    return list(edges.values())


def correlate(
    findings: list[Finding], blueprint: BlueprintModel, evidence: list[EvidenceItem]
) -> list[Correlation]:
    """Link symptoms on services that depend on each other. States possibility, never cause."""
    symptoms: dict[str, list[Finding]] = defaultdict(list)
    for finding in findings:
        if (
            finding.category in _SYMPTOM_CATEGORIES
            and PRIORITY_ORDER[finding.priority] <= PRIORITY_ORDER[Priority.MEDIUM]
        ) and finding.issue not in ("single_instance", "replicas_colocated"):  # Risks, not symptoms.
            symptoms[finding.component].append(finding)
    correlations = []
    done: set[tuple[str, str]] = set()
    ordered = sorted(relationship_edges(blueprint, evidence), key=lambda e: e[1] != Nature.OBSERVED)
    for edge, nature, refs in ordered:
        pair = (edge.source, edge.target)
        if pair in done or not symptoms.get(edge.source) or not symptoms.get(edge.target):
            continue
        done.add(pair)
        upstream, caller = symptoms[edge.target], symptoms[edge.source]
        correlations.append(
            Correlation(
                components=[edge.source, edge.target],
                statement=f"{edge.source} depends on {edge.target}, and both show problems in the same window "
                f"({_lower_first(upstream[0].title)}; {_lower_first(caller[0].title)}). {edge.target} may be contributing to the "
                f"symptoms on {edge.source}. Matching timing does not prove it.",
                finding_fingerprints=_unique([f.fingerprint for f in upstream + caller]),
                evidence_refs=_unique(refs + [r for f in upstream[:3] + caller[:3] for r in f.evidence_refs]),
                confidence=0.65 if nature == Nature.OBSERVED else 0.5,
            )
        )
    return correlations


def recommend(findings: list[Finding]) -> list[Recommendation]:
    """One recommendation per issue type, covering every affected resource."""
    grouped: dict[str, list[Finding]] = defaultdict(list)
    for finding in findings:
        if finding.priority != Priority.INFORMATIONAL:
            grouped[finding.issue].append(finding)
    result = []
    for group in grouped.values():
        lead = group[0]  # Findings arrive sorted, so the first is the most urgent.
        names = _unique([f.component for f in group])
        shown = ", ".join(names[:4]) + (f" and {len(names) - 4} more" if len(names) > 4 else "")
        result.append(
            Recommendation(
                title=lead.title if len(names) == 1 else f"{lead.title}, and {len(names) - 1} more affected",
                action=lead.recommended_action if len(names) == 1 else f"For {shown}: {_generic(lead)}",
                rationale=lead.impact,
                priority=lead.priority,
                resources=names,
                finding_fingerprints=[f.fingerprint for f in group],
            )
        )
    return sorted(result, key=lambda r: (PRIORITY_ORDER[r.priority], -len(r.resources)))


def _lower_first(text: str) -> str:
    return text[0].lower() + text[1:]


def _generic(finding: Finding) -> str:
    return _lower_first(finding.recommended_action.replace(finding.component, "each one"))


def health_status(findings: list[Finding], evidence: list[EvidenceItem]) -> dict[str, str]:
    """Overall health from the most urgent finding that rests on observed evidence."""
    observed = {e.ref for e in evidence if e.nature == Nature.OBSERVED and e.kind != "dashboard"}
    if not observed:
        return {
            "status": "unknown",
            "reason": "No runtime data was collected, so current health is not known.",
        }
    live = [f for f in findings if set(f.evidence_refs) & observed]
    counts = {p: sum(f.priority == p for f in live) for p in Priority}
    if counts[Priority.CRITICAL]:
        return {
            "status": "critical",
            "reason": f"{plural(counts[Priority.CRITICAL], 'critical finding')} from observed data.",
        }
    if counts[Priority.HIGH]:
        return {
            "status": "degraded",
            "reason": f"{plural(counts[Priority.HIGH], 'high-priority finding')} from observed data.",
        }
    if counts[Priority.MEDIUM]:
        return {
            "status": "at_risk",
            "reason": f"{plural(counts[Priority.MEDIUM], 'medium-priority finding')} from observed data.",
        }
    return {"status": "healthy", "reason": "No finding above low priority in the collected data."}
