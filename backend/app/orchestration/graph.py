"""The supervisor, expressed as an explicit LangGraph state machine.

validate -> load blueprint -> collect -> plan -> agents (parallel) -> aggregate -> validate evidence
         -> report -> persist. Scans without usable input leave through `abort`.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send

from app.agents.base import Agent, AgentContext
from app.agents.registry import AGENTS
from app.agents.remediation import remediation_for
from app.agents.report import build_report
from app.connectors.base import ConnectionSpec, Connector, ConnectorError
from app.connectors.registry import build_connector
from app.errors import AppError
from app.llm.base import LLMProvider
from app.logging import get_logger
from app.models.domain import (
    AgentName,
    AgentOutput,
    CollectionIssue,
    CollectionResult,
    CollectionScope,
    EvidenceItem,
    FollowUp,
    FollowUpOutcome,
    Nature,
    Provenance,
    SourceKind,
    TaskStatus,
)
from app.models.quantity import plural
from app.orchestration import aggregate as combine
from app.orchestration.follow_up import check_marks
from app.orchestration.state import AgentTaskState, ScanSink, ScanState, SourceReport
from app.services.blueprints import merge_models, parse_blueprint

log = get_logger("supervisor")


@dataclass
class SupervisorConfig:
    collect_timeout: float = 45
    agent_timeout: float = 60
    agent_concurrency: int = 4
    max_attempts: int = 2
    retry_delay: float = 0.5
    max_evidence: int = 2000
    connector_factory: Callable[[ConnectionSpec], Connector] = build_connector
    agents: dict[AgentName, Agent] = field(default_factory=lambda: dict(AGENTS))


class Supervisor:
    def __init__(self, sink: ScanSink, llm: LLMProvider, config: SupervisorConfig | None = None) -> None:
        self.sink = sink
        self.llm = llm
        self.config = config or SupervisorConfig()
        self._slots = asyncio.Semaphore(self.config.agent_concurrency)
        self.graph = self._build()

    def _build(self) -> Any:
        graph = StateGraph(ScanState)
        graph.add_node("validate_scan", self.validate_scan)
        graph.add_node("load_blueprint", self.load_blueprint)
        graph.add_node("collect_evidence", self.collect_evidence)
        graph.add_node("plan_agents", self.plan_agents)
        graph.add_node("run_agent", self.run_agent)
        graph.add_node("aggregate_findings", self.aggregate_findings)
        graph.add_node("validate_evidence", self.validate_evidence)
        graph.add_node("generate_report", self.generate_report)
        graph.add_node("persist_results", self.persist_results)
        graph.add_node("abort", self.abort)
        graph.add_edge(START, "validate_scan")
        graph.add_conditional_edges(
            "validate_scan", self._continue_to("load_blueprint"), ["load_blueprint", "abort"]
        )
        graph.add_edge("load_blueprint", "collect_evidence")
        graph.add_conditional_edges(
            "collect_evidence", self._continue_to("plan_agents"), ["plan_agents", "abort"]
        )
        graph.add_conditional_edges("plan_agents", self.dispatch, ["run_agent", "aggregate_findings"])
        graph.add_edge("run_agent", "aggregate_findings")
        graph.add_edge("aggregate_findings", "validate_evidence")
        graph.add_edge("validate_evidence", "generate_report")
        graph.add_edge("generate_report", "persist_results")
        graph.add_edge("persist_results", END)
        graph.add_edge("abort", END)
        return graph.compile()

    @staticmethod
    def _continue_to(target: str) -> Callable[[ScanState], str]:
        def route(state: ScanState) -> str:
            return "abort" if state.get("error") else target

        return route

    async def run(self, state: ScanState) -> ScanState:
        return await self.graph.ainvoke(state)

    # --- Nodes ---

    async def validate_scan(self, state: ScanState) -> dict[str, Any]:
        request = state["request"]
        await self.sink.event("validate", "Checking the scan configuration.")
        if request.window_end <= request.window_start:
            return {"error": "The time range is empty."}
        if not request.connections and not request.blueprints:
            return {"error": "Nothing to analyze: choose at least one data source or blueprint."}
        if not request.agents:
            return {"error": "Choose at least one agent."}
        return {}

    async def load_blueprint(self, state: ScanState) -> dict[str, Any]:
        request = state["request"]
        issues: list[CollectionIssue] = []
        models = []
        for item in request.blueprints:
            try:
                _, model = await asyncio.to_thread(parse_blueprint, item.filename, item.content)
                models.append(model)
            except AppError as exc:
                issues.append(CollectionIssue(source=item.filename, code=exc.code, message=exc.message))
        blueprint = merge_models(models)
        evidence = blueprint_evidence(blueprint)
        if request.blueprints:
            await self.sink.event(
                "blueprint",
                f"Read {len(models)} of {len(request.blueprints)} blueprint files: {len(blueprint.workloads())} workloads and "
                f"{len(blueprint.edges)} relationships.",
                "warning" if issues else "info",
            )
        return {"blueprint": blueprint, "evidence": evidence, "issues": issues}

    async def collect_evidence(self, state: ScanState) -> dict[str, Any]:
        request = state["request"]
        window = (request.window_end - request.window_start).total_seconds()
        scope = CollectionScope(
            start=request.window_start,
            end=request.window_end,
            step_seconds=max(5, min(60, int(window // 120))),
        )
        results = await asyncio.gather(*(self._collect(c, scope) for c in request.connections))
        evidence, issues = list(state["evidence"]), list(state["issues"])
        missing: set[str] = set()
        reported: set[str] = set()
        sources = []
        for source, result in results:
            sources.append(source)
            evidence += result.evidence
            issues += result.issues
            missing |= set(result.missing_metrics)
            reported |= {e.metric for e in result.evidence if e.metric}
        if len(evidence) > self.config.max_evidence:
            issues.append(
                CollectionIssue(
                    source="supervisor",
                    code="evidence_truncated",
                    message=f"Only {self.config.max_evidence} of {len(evidence)} evidence items were kept.",
                )
            )
            evidence = evidence[: self.config.max_evidence]
        for number, item in enumerate(evidence, 1):
            item.ref = f"E-{number:03d}"
        by_resource = {
            (e.kind, e.provenance.location, e.resource): e.ref
            for e in evidence
            if e.nature == Nature.DECLARED
        }
        for component in state["blueprint"].workloads():
            component.evidence_ref = by_resource.get(("declared_workload", component.source, component.name))
        update = {
            "evidence": evidence,
            "issues": issues,
            "sources": sources,
            "missing_metrics": sorted(missing - reported),
            "blueprint": state["blueprint"],
        }
        if not evidence:
            reasons = "; ".join(f"{s.name}: {s.message}" for s in sources if s.status == TaskStatus.FAILED)
            update["error"] = f"No evidence could be collected. {reasons}".strip()
        else:
            await self.sink.save_evidence(evidence)
            await self.sink.event("collect", f"Collected {plural(len(evidence), 'piece')} of evidence.")
        return update

    async def _collect(
        self, spec: ConnectionSpec, scope: CollectionScope
    ) -> tuple[SourceReport, CollectionResult]:
        await self.sink.task_started("collect", spec.name)
        error = ConnectorError("internal", "Collection did not run.")
        for attempt in range(1, self.config.max_attempts + 1):
            connector: Connector | None = None
            try:
                connector = self.config.connector_factory(spec)
                async with asyncio.timeout(self.config.collect_timeout):
                    result = await connector.collect(scope)
                message = f"{plural(len(result.evidence), 'item')} collected" + (
                    f", {plural(len(result.issues), 'problem')}" if result.issues else ""
                )
                source = SourceReport(
                    connection_id=spec.id,
                    name=spec.name,
                    kind=spec.kind.value,
                    status=TaskStatus.SUCCEEDED,
                    evidence_count=len(result.evidence),
                    message=message,
                    fixture=connector.fixture,
                )
                await self.sink.task_finished(
                    "collect",
                    spec.name,
                    TaskStatus.SUCCEEDED,
                    message=message,
                    data={"connection_id": spec.id},
                )
                return source, result
            except TimeoutError:
                error = ConnectorError(
                    "timeout", f"Collection took longer than {self.config.collect_timeout:g} s."
                )
            except ConnectorError as exc:
                error = exc
            except Exception as exc:
                log.exception("collector_crashed", connection=spec.name)
                error = ConnectorError("internal", f"Unexpected {type(exc).__name__} while collecting.")
            finally:
                if connector is not None:
                    await connector.aclose()
            if not error.retryable or attempt == self.config.max_attempts:
                break
            await asyncio.sleep(self.config.retry_delay * attempt)
        await self.sink.task_finished("collect", spec.name, TaskStatus.FAILED, message=error.message)
        source = SourceReport(
            connection_id=spec.id,
            name=spec.name,
            kind=spec.kind.value,
            status=TaskStatus.FAILED,
            message=error.message,
        )
        return source, CollectionResult(issues=[error.as_issue(spec.name)])

    def _context(self, state: ScanState | AgentTaskState) -> AgentContext:
        request = state["request"]
        return AgentContext(
            evidence=state["evidence"],
            blueprint=state["blueprint"],
            policy=request.policy,
            profile=request.profile,
            scope=CollectionScope(start=request.window_start, end=request.window_end),
            missing_metrics=state["missing_metrics"],
            sources={s.kind for s in state["sources"] if s.status == TaskStatus.SUCCEEDED},
        )

    async def plan_agents(self, state: ScanState) -> dict[str, Any]:
        """Choose agents from what the user allowed and what the evidence supports."""
        context = self._context(state)
        plan: list[AgentName] = []
        skipped: dict[str, str] = {}
        for name, agent in self.config.agents.items():
            reason = (
                "Not selected for this scan."
                if name not in state["request"].agents
                else agent.applies(context)
            )
            if reason is None:
                plan.append(name)
                continue
            skipped[name.value] = reason
            await self.sink.task_finished("agent", name.value, TaskStatus.SKIPPED, message=reason)
        await self.sink.event(
            "plan",
            f"Running {plural(len(plan), 'agent')}: {', '.join(p.label for p in plan) or 'none'}.",
        )
        return {"plan": plan, "skipped": skipped}

    def dispatch(self, state: ScanState) -> list[Send] | str:
        if not state["plan"]:
            return "aggregate_findings"
        shared: dict[str, Any] = {
            k: state[k] for k in ("request", "blueprint", "evidence", "sources", "missing_metrics")
        }
        return [Send("run_agent", {**shared, "agent": name}) for name in state["plan"]]

    async def run_agent(self, state: AgentTaskState) -> dict[str, Any]:
        """Run one agent. A failure is recorded in its output, so the rest of the scan continues."""
        name = state["agent"]
        async with self._slots:
            await self.sink.task_started("agent", name.value)
            started = time.perf_counter()
            output = AgentOutput(agent=name, status=TaskStatus.FAILED, error="The agent did not run.")
            for attempt in range(1, self.config.max_attempts + 1):
                try:
                    async with asyncio.timeout(self.config.agent_timeout):
                        output = await self.config.agents[name].run(
                            self._context(state), self.llm, state["request"].share_level
                        )
                    output.attempts = attempt
                    break
                except TimeoutError:
                    message = f"No result within {self.config.agent_timeout:g} s."
                except Exception as exc:
                    log.exception("agent_failed", agent=name.value, attempt=attempt)
                    message = f"Unexpected {type(exc).__name__}. Details are in the worker log."
                output = AgentOutput(agent=name, status=TaskStatus.FAILED, error=message, attempts=attempt)
                if attempt < self.config.max_attempts:
                    await asyncio.sleep(self.config.retry_delay * attempt)
            output.duration_ms = round((time.perf_counter() - started) * 1000)
            await self.sink.task_finished(
                "agent",
                name.value,
                output.status,
                message=output.error or output.summary,
                data={
                    "findings": len(output.findings),
                    "attempts": output.attempts,
                    "usage": output.usage.model_dump(),
                    "warnings": output.warnings,
                },
            )
        return {"outputs": [output]}

    async def aggregate_findings(self, state: ScanState) -> dict[str, Any]:
        order = list(AgentName)
        outputs = sorted(state.get("outputs", []), key=lambda o: order.index(o.agent))
        conflicts = combine.find_conflicts(state["evidence"])
        findings = combine.merge_findings([f for o in outputs for f in o.findings])
        findings = combine.sort_findings(combine.apply_conflicts(findings, conflicts))
        await self.sink.event("aggregate", f"Combined agent results into {plural(len(findings), 'finding')}.")
        return {"findings": findings, "conflicts": conflicts}

    async def validate_evidence(self, state: ScanState) -> dict[str, Any]:
        findings, notes = combine.validate_findings(state["findings"], state["evidence"])
        context = self._context(state)
        findings = [f.model_copy(update={"remediation": remediation_for(f, context)}) for f in findings]
        correlations = combine.correlate(findings, state["blueprint"], state["evidence"])
        await self.sink.event(
            "verify",
            f"Checked evidence for {plural(len(findings), 'finding')}.",
            "warning" if notes else "info",
        )
        follow_ups = check_marks(
            state["request"], findings, state["evidence"], state["sources"], state.get("outputs", [])
        )
        if follow_ups:
            await self._report_follow_ups(follow_ups)
        return {
            "findings": findings,
            "follow_ups": follow_ups,
            "validation_notes": notes,
            "correlations": correlations,
            "recommendations": combine.recommend(findings),
        }

    async def _report_follow_ups(self, follow_ups: list[FollowUp]) -> None:
        def named(*outcomes: FollowUpOutcome) -> list[str]:
            return [f.title for f in follow_ups if f.outcome in outcomes]

        for titles, text, level in (
            (named(FollowUpOutcome.STILL_PRESENT), "marked as corrected but still present", "warning"),
            (named(FollowUpOutcome.RETURNED), "back after an earlier scan confirmed the fix", "warning"),
            (named(FollowUpOutcome.MORE_URGENT), "marked as not needed but more urgent now", "warning"),
            (named(FollowUpOutcome.CONFIRMED), "marked as corrected and confirmed fixed", "info"),
            (named(FollowUpOutcome.NOT_CHECKED), "marked as corrected but could not be checked", "info"),
        ):
            if titles:
                more = f" and {len(titles) - 3} more" if len(titles) > 3 else ""
                await self.sink.event(
                    "follow_up",
                    f"{plural(len(titles), 'finding')} {text}: {'; '.join(titles[:3])}{more}.",
                    level,
                )

    async def generate_report(self, state: ScanState) -> dict[str, Any]:
        await self.sink.task_started("report", "report_generation")
        report = await build_report(state, self.llm)
        await self.sink.task_finished(
            "report",
            "report_generation",
            TaskStatus.SUCCEEDED,
            message="Report generated.",
            data={"narrative": report["narrative_source"]},
        )
        return {"report": report}

    async def persist_results(self, state: ScanState) -> dict[str, Any]:
        await self.sink.save_results(state)
        await self.sink.event("complete", "The report is ready.")
        return {}

    async def abort(self, state: ScanState) -> dict[str, Any]:
        await self.sink.event("abort", state["error"], "error")
        return {}


def blueprint_evidence(blueprint: Any) -> list[EvidenceItem]:
    """Declared state as evidence, marked so it is never mistaken for an observation."""
    now = datetime.now(UTC)
    items = []
    for component in blueprint.workloads():
        items.append(
            EvidenceItem(
                kind="declared_workload",
                resource=component.name,
                title=f"Declared {component.kind} {component.name}",
                nature=Nature.DECLARED,
                metric="declared_replicas" if component.replicas is not None else None,
                unit="replicas" if component.replicas is not None else None,
                value=float(component.replicas) if component.replicas is not None else None,
                data=component.model_dump(exclude={"evidence_ref"}),
                observed_at=now,
                provenance=Provenance(source=SourceKind.BLUEPRINT, location=component.source),
            )
        )
    targets: dict[str, list[Any]] = {}
    for edge in blueprint.edges:
        targets.setdefault(edge.source, []).append(edge)
    for source, edges in targets.items():
        items.append(
            EvidenceItem(
                kind="declared_dependencies",
                resource=source,
                nature=Nature.DECLARED,
                title=f"Declared dependencies of {source}: {', '.join(dict.fromkeys(e.target for e in edges))}",
                data={"edges": [e.model_dump() for e in edges]},
                observed_at=now,
                provenance=Provenance(source=SourceKind.BLUEPRINT, location=edges[0].declared_in),
            )
        )
    return items
