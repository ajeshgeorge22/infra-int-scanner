from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from app.llm.base import LLMError, LLMProvider, LLMTask
from app.llm.factory import ShareLevel
from app.llm.grounding import ungrounded_numbers, unknown_refs
from app.models.domain import (
    PRIORITY_ORDER,
    AgentInterpretation,
    AgentName,
    AgentOutput,
    BlueprintModel,
    Category,
    CollectionScope,
    EvidenceItem,
    Finding,
    LLMUsage,
    Priority,
    WorkloadProfile,
)
from app.models.policy import AnalysisPolicy


@dataclass
class AgentContext:
    """Everything an agent may use. Agents get evidence, never connectors or credentials."""

    evidence: list[EvidenceItem]
    blueprint: BlueprintModel
    policy: AnalysisPolicy
    profile: WorkloadProfile
    scope: CollectionScope
    missing_metrics: list[str] = field(default_factory=list)
    sources: set[str] = field(default_factory=set)

    def of_kind(self, kind: str) -> list[EvidenceItem]:
        return [e for e in self.evidence if e.kind == kind]

    def series(self, metric: str) -> list[EvidenceItem]:
        return [e for e in self.evidence if e.kind == "timeseries" and e.metric == metric]

    def series_for(self, metric: str, component: str) -> EvidenceItem | None:
        return next((e for e in self.series(metric) if e.component == component), None)

    def dependents_of(self, component: str) -> list[str]:
        return sorted(
            {e.source for e in self.blueprint.edges if e.target == component and e.source != component}
        )


def fmt(value: float | None, unit: str | None) -> str:
    if value is None:
        return "unknown"
    if unit == "ratio":
        return f"{value * 100:.1f}%"
    if unit == "s":
        return f"{value * 1000:.0f} ms" if value < 1 else f"{value:.2f} s"
    if unit in ("bytes", "bytes/s"):
        suffix = "/s" if unit == "bytes/s" else ""
        for name, size in (("GiB", 2**30), ("MiB", 2**20), ("KiB", 2**10)):
            if value >= size:
                return f"{value / size:.1f} {name}{suffix}"
        return f"{value:.0f} B{suffix}"
    text = f"{value:.0f}" if value >= 100 or float(value).is_integer() else f"{value:.2f}"
    if value == 1 and unit and unit.isalpha() and unit.endswith("s"):
        unit = unit[:-1]
    return f"{text} {unit}" if unit else text


def breach_fraction(item: EvidenceItem, threshold: float) -> float:
    points = item.data.get("points") or []
    return sum(v >= threshold for _, v in points) / len(points) if points else 0.0


def stat(item: EvidenceItem, name: str) -> float:
    return float(item.data["stats"][name])


def trend(item: EvidenceItem) -> float | None:
    """Late-window average over early-window average; None when the early value is effectively zero."""
    early = stat(item, "early_avg")
    return stat(item, "recent_avg") / early if early > 1e-9 else None


def series_confidence(*items: EvidenceItem, minimum_samples: int = 4, ceiling: float = 0.95) -> float:
    """Direct measurements start high; sparse or partial coverage lowers the figure."""
    score = ceiling
    for item in items:
        samples, coverage = stat(item, "samples"), stat(item, "coverage")
        if samples < minimum_samples:
            score = min(score, 0.45)
        elif coverage < 0.5:
            score = min(score, 0.7)
    return round(score, 2)


def lower(priority: Priority) -> Priority:
    order = list(Priority)
    return order[min(order.index(priority) + 1, len(order) - 1)]


def make_finding(
    agent: AgentName,
    issue: str,
    category: Category,
    priority: Priority,
    resource: str,
    evidence: Iterable[EvidenceItem],
    *,
    title: str,
    description: str,
    impact: str,
    action: str,
    confidence: float,
    facts: list[str] | None = None,
    inferences: list[str] | None = None,
    limitations: list[str] | None = None,
) -> Finding:
    items = list(evidence)
    notes = list(limitations or [])
    for item in items:
        notes += [a for a in item.provenance.assumptions if a not in notes]
    return Finding(
        issue=issue,
        agent=agent,
        category=category,
        priority=priority,
        resource=resource,
        title=title,
        description=description,
        impact=impact,
        recommended_action=action,
        confidence=confidence,
        evidence_refs=list(dict.fromkeys(e.ref for e in items)),
        facts=facts or [],
        inferences=inferences or [],
        limitations=notes,
        observed_from=min((e.window_start or e.observed_at for e in items), default=None),
        observed_to=max((e.window_end or e.observed_at for e in items), default=None),
        contributing_agents=[agent],
    )


def threshold_finding(
    ctx: AgentContext,
    agent: AgentName,
    item: EvidenceItem,
    priority: Priority | None,
    threshold: float,
    *,
    issue: str,
    category: Category,
    label: str,
    impact: str,
    action: str,
    threshold_name: str = "threshold",
    inferences: list[str] | None = None,
    extra: Iterable[EvidenceItem] = (),
) -> Finding | None:
    """Finding for a metric that stayed above a limit. `priority` is based on the recent average."""
    share = breach_fraction(item, threshold)
    recovered = priority is None
    if priority is None:
        if share < ctx.policy.breach_fraction:
            return None
        priority = Priority.MEDIUM  # Breached for part of the window but below the limit most recently.
    recent, peak = stat(item, "recent_avg"), stat(item, "max")
    samples = int(stat(item, "samples"))
    subject = item.title.split(" for ", 1)[-1]
    limit = f"{threshold_name} of {fmt(threshold, item.unit)}"
    article = "an" if threshold_name[0] in "aeiou" else "a"
    if recovered:
        description = (
            f"{label} on {subject}: it reached {fmt(peak, item.unit)} earlier in the window, against {article} {limit}. "
            f"The recent average of {fmt(recent, item.unit)} is below it again."
        )
    else:
        description = (
            f"{label} on {subject}: the recent average was {fmt(recent, item.unit)} against {article} {limit}, "
            f"over {samples} samples."
        )
    facts = [
        f"{item.title} averaged {fmt(recent, item.unit)} in the last third of the window and peaked at {fmt(peak, item.unit)}.",
        f"{share * 100:.0f}% of plotted samples were at or above the {limit}.",
    ]
    change = trend(item)
    if change and change >= ctx.policy.trend_ratio:
        facts.append(f"The late-window average was {change:.1f} times the early-window average.")
    return make_finding(
        agent,
        issue,
        category,
        priority,
        item.resource,
        [item, *extra],
        title=f"{label} on {subject}",
        description=description,
        impact=impact,
        action=action,
        facts=facts,
        inferences=inferences,
        confidence=series_confidence(item, minimum_samples=ctx.policy.min_samples),
    )


class Agent(ABC):
    """Specialist agent: deterministic analysis first, then an optional, checked LLM interpretation."""

    name: AgentName
    title: str
    focus: str

    @abstractmethod
    def applies(self, ctx: AgentContext) -> str | None:
        """A reason to skip this agent, or None when it has something to analyze."""

    @abstractmethod
    def analyze(self, ctx: AgentContext) -> AgentOutput: ...

    async def run(self, ctx: AgentContext, llm: LLMProvider, share: ShareLevel) -> AgentOutput:
        output = await asyncio.to_thread(self.analyze, ctx)
        output.findings.sort(key=lambda f: PRIORITY_ORDER[f.priority])
        if output.findings:
            await self._interpret(ctx, output, llm, share)
        return output

    async def _interpret(
        self, ctx: AgentContext, output: AgentOutput, llm: LLMProvider, share: ShareLevel
    ) -> None:
        payload = build_payload(ctx, output, share)
        task = LLMTask(
            name=f"interpret_{self.name.value}",
            instructions=f"You are the {self.title}. Focus on {self.focus}. Summarize the findings in two or three "
            "sentences, then list up to three hypotheses that connect them. Return an empty hypothesis list when "
            "the data does not suggest a connection.",
            payload=payload,
        )
        try:
            result, usage = await llm.generate(task, AgentInterpretation)
        except LLMError as exc:
            # The deterministic result stands on its own, so a model failure costs only the commentary.
            output.warnings.append(f"LLM interpretation unavailable: {exc.message}")
            output.usage = LLMUsage(provider=llm.name, model=llm.model)
            return
        output.usage = usage
        valid = {e.ref for e in ctx.evidence}
        if ungrounded_numbers(result.summary, payload) or unknown_refs([], result.summary, valid):
            output.warnings.append(
                "The LLM summary was discarded because it contained figures or refs not in the data."
            )
        else:
            output.summary = result.summary
        for hypothesis in result.hypotheses[:3]:
            if (
                not hypothesis.evidence_refs
                or unknown_refs(hypothesis.evidence_refs, hypothesis.statement, valid)
                or ungrounded_numbers(hypothesis.statement, payload)
            ):
                output.warnings.append(
                    "An LLM hypothesis was discarded because its evidence could not be verified."
                )
            else:
                output.hypotheses.append(hypothesis)


def build_payload(ctx: AgentContext, output: AgentOutput, share: ShareLevel) -> dict[str, Any]:
    """The only scan content that can reach an LLM. Log samples are included at the "evidence" level only."""
    refs = {r for f in output.findings for r in f.evidence_refs}
    evidence = []
    for item in ctx.evidence:
        if item.ref not in refs:
            continue
        entry: dict[str, Any] = {"ref": item.ref, "title": item.title, "value": item.value, "unit": item.unit}
        if share == "evidence":
            if "stats" in item.data:
                entry["stats"] = item.data["stats"]
            if item.kind == "log_summary":
                entry["templates"] = [
                    {"sample": t["sample"], "count": t["count"]} for t in item.data["templates"][:5]
                ]
            if item.kind == "warning_event":
                entry["message"] = item.data["message"]
        evidence.append(entry)
    return {
        "deterministic_summary": output.summary,
        "finding_count": len(output.findings),
        "findings": [
            {
                "title": f.title,
                "priority": f.priority.value,
                "resource": f.component,
                "description": f.description,
                "facts": f.facts,
                "evidence_refs": f.evidence_refs,
            }
            for f in output.findings[:20]
        ],
        "evidence": evidence[:40],
        "missing_data": output.missing_data,
    }


def describe_findings(findings: list[Finding], nothing: str) -> str:
    """Plain summary used when no LLM text is available."""
    if not findings:
        return nothing
    ordered = sorted(findings, key=lambda f: PRIORITY_ORDER[f.priority])
    counts = [f"{n} {p.value}" for p in Priority if (n := sum(f.priority == p for f in ordered))]
    text = f"{len(ordered)} finding{'s' if len(ordered) != 1 else ''} ({', '.join(counts)})."
    top = [f.title for f in ordered if f.priority in (Priority.CRITICAL, Priority.HIGH, Priority.MEDIUM)][:3]
    return f"{text} Most important: {'; '.join(top)}." if top else text
