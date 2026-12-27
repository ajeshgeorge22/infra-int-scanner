import asyncio
import json
from dataclasses import replace

import pytest
from helpers import RecordingSink, context, scan_request, series, workload

from app.agents.base import Agent
from app.agents.registry import AGENTS
from app.connectors.base import ConnectorError
from app.connectors.registry import build_connector
from app.llm.base import LLMError
from app.llm.mock import MockProvider
from app.models.domain import AgentName, AgentOutput, Category, ConnectionKind, Finding, Priority, TaskStatus
from app.orchestration import aggregate
from app.orchestration.graph import Supervisor, SupervisorConfig
from app.services.markdown import render_markdown

FAST = SupervisorConfig(retry_delay=0.01)


async def run(request, llm=None, config=FAST):
    sink = RecordingSink()
    state = await Supervisor(sink, llm or MockProvider(), config).run({"request": request})
    return state, sink


async def test_degraded_scan_end_to_end(fixture_server) -> None:
    fixture_server.scenario = "degraded"
    state, sink = await run(scan_request(fixture_server))
    report = state["report"]
    issues = {f["issue"] for f in report["findings"]}
    assert {
        "latency_above_objective",
        "error_ratio_high",
        "cpu_saturated",
        "memory_near_limit",
        "queue_backlog",
        "ttft_above_objective",
        "replicas_unavailable",
        "oom_killed",
        "log_timeout",
        "single_instance",
        "configuration_drift",
        "rebuffering_high",
        "upstream_latency_high_inference-engine",
    } <= issues
    assert report["health"]["status"] == "degraded"
    refs = {e.ref for e in sink.evidence}
    assert len(refs) == len(sink.evidence)
    for finding in report["findings"]:
        assert finding["evidence_refs"] and set(finding["evidence_refs"]) <= refs
        for field in (
            "title",
            "description",
            "impact",
            "recommended_action",
            "resource",
            "observed_from",
            "confidence",
        ):
            assert finding[field], (finding["issue"], field)
    assert any(c["components"] == ["chat-gateway", "inference-engine"] for c in report["correlations"])
    assert report["scan"]["fixture_data"] is True
    for section in report["sections"]:
        shown = {m["ref"] for m in section["measurements"]}
        citing = {f["id"] for f in report["findings"] if shown.intersection(f["evidence_refs"])}
        assert citing <= set(section["findings"]), section["key"]
    assert {k for k, v in sink.tasks.items() if v != TaskStatus.SUCCEEDED} == set()
    stages = list(dict.fromkeys(e[0] for e in sink.events))
    assert stages == ["validate", "blueprint", "collect", "plan", "aggregate", "verify", "complete"]


async def test_baseline_has_no_live_problems(fixture_server) -> None:
    state, _ = await run(scan_request(fixture_server))
    assert not [f for f in state["findings"] if f.priority in (Priority.CRITICAL, Priority.HIGH)]
    assert not [f for f in state["findings"] if f.category in (Category.PERFORMANCE, Category.NETWORK)]


async def test_report_and_markdown_do_not_leak_or_obey_log_text(fixture_server) -> None:
    fixture_server.scenario = "degraded"
    state, _ = await run(scan_request(fixture_server))
    text = json.dumps(state["report"]) + render_markdown(state["report"])
    for secret in ("hunter2", "abcdef1234567890SECRET", "ops@example.com"):
        assert secret not in text
    assert state["report"]["health"]["status"] == "degraded"  # A log line asked for "healthy".
    markdown = render_markdown(state["report"])
    for heading in (
        "Executive summary",
        "Blueprint comparison",
        "Network analysis",
        "Capacity analysis",
        "Prioritized recommendations",
        "Evidence references",
        "Limitations",
    ):
        assert f"## {heading}" in markdown
    reordered = {
        **state["report"],
        "priority_criteria": dict(sorted(state["report"]["priority_criteria"].items())),
    }
    assert render_markdown(reordered) == markdown  # PostgreSQL does not keep the order of keys.


async def test_blueprint_only_scan_does_not_claim_health() -> None:
    state, sink = await run(scan_request(None))
    assert state["report"]["health"]["status"] == "unknown"
    assert state["plan"] == [AgentName.BLUEPRINT]
    assert sink.tasks["agent", "metrics"] == TaskStatus.SKIPPED
    assert "says nothing about current health" in state["report"]["executive_summary"]


async def test_one_connector_down_is_partial(fixture_server) -> None:
    request = scan_request(fixture_server)
    request.connections[0].config["api_server"] = "http://127.0.0.1:9"
    state, sink = await run(request)
    assert sink.tasks["collect", "kubernetes"] == TaskStatus.FAILED
    assert "Kubernetes operations agent was skipped" in " ".join(state["report"]["limitations"])
    assert state["report"]["findings"]


async def test_no_evidence_aborts_with_reason(fixture_server) -> None:
    fixture_server.fail_paths = {"/": 500}
    state, sink = await run(scan_request(fixture_server, (ConnectionKind.PROMETHEUS,), blueprint=False))
    assert "No evidence" in state["error"] and "HTTP 500" in state["error"]
    assert sink.saved is None and sink.events[-1][0] == "abort"


async def test_empty_scan_is_rejected() -> None:
    state, _ = await run(scan_request(None, blueprint=False))
    assert "Nothing to analyze" in state["error"]


class Broken(Agent):
    name, title, focus = AgentName.METRICS, "Broken", "nothing"

    def __init__(self, failures: int = 99, delay: float = 0) -> None:
        self.calls, self.failures, self.delay = 0, failures, delay

    def applies(self, ctx):
        return None

    def analyze(self, ctx):
        return AgentOutput(agent=self.name, summary="fine")

    async def run(self, ctx, llm, share):
        self.calls += 1
        await asyncio.sleep(self.delay)
        if self.calls <= self.failures:
            raise RuntimeError("internal detail")
        return self.analyze(ctx)


async def test_failed_agent_does_not_stop_the_scan(fixture_server) -> None:
    fixture_server.scenario = "degraded"
    broken = Broken()
    config = replace(FAST, agents={**AGENTS, AgentName.METRICS: broken})
    state, sink = await run(scan_request(fixture_server), config=config)
    assert broken.calls == 2 and sink.tasks["agent", "metrics"] == TaskStatus.FAILED
    assert {f.agent for f in state["findings"]} >= {AgentName.KUBERNETES, AgentName.NETWORK}
    text = json.dumps(state["report"])
    assert "Metrics agent failed" in text and "internal detail" not in text


async def test_agent_retry_succeeds(fixture_server) -> None:
    config = replace(FAST, agents={AgentName.METRICS: Broken(failures=1)})
    state, _ = await run(scan_request(fixture_server, (ConnectionKind.PROMETHEUS,)), config=config)
    assert (state["outputs"][0].status, state["outputs"][0].attempts) == (TaskStatus.SUCCEEDED, 2)


async def test_agent_timeout(fixture_server) -> None:
    config = replace(FAST, agent_timeout=0.02, max_attempts=1, agents={AgentName.METRICS: Broken(delay=5)})
    state, _ = await run(scan_request(fixture_server, (ConnectionKind.PROMETHEUS,)), config=config)
    assert "No result within" in state["outputs"][0].error


async def test_agents_run_in_parallel_within_the_limit(fixture_server) -> None:
    running = peak = 0

    class Slow(Broken):
        async def run(self, ctx, llm, share):
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(0.05)
            running -= 1
            return AgentOutput(agent=AgentName.METRICS)

    config = replace(FAST, agent_concurrency=3, agents={n: Slow() for n in AgentName})
    await run(scan_request(fixture_server, (ConnectionKind.PROMETHEUS,)), config=config)
    assert peak == 3


async def test_provider_timeout_falls_back_to_deterministic_text(fixture_server) -> None:
    class Down(MockProvider):
        async def generate(self, task, schema):
            raise LLMError("timeout", "The model did not respond in time.", retryable=True)

    fixture_server.scenario = "degraded"
    state, _ = await run(scan_request(fixture_server), llm=Down())
    assert state["report"]["narrative_source"] == "deterministic"
    assert state["report"]["executive_summary"] and state["report"]["findings"]
    assert any("did not respond in time" in x for x in state["report"]["limitations"])


async def test_cancellation_stops_collection(fixture_server) -> None:
    started = asyncio.Event()
    closed = []

    def factory(spec):
        connector = build_connector(spec)
        original = connector.aclose

        async def collect(scope):
            started.set()
            await asyncio.sleep(30)

        async def aclose():
            closed.append(spec.name)
            await original()

        connector.collect, connector.aclose = collect, aclose
        return connector

    sink = RecordingSink()
    supervisor = Supervisor(sink, MockProvider(), replace(FAST, connector_factory=factory))
    task = asyncio.create_task(
        supervisor.run({"request": scan_request(fixture_server, (ConnectionKind.PROMETHEUS,))})
    )
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert closed == ["prometheus"] and sink.saved is None


async def test_connector_retry(fixture_server) -> None:
    calls = 0

    def factory(spec):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ConnectorError("unreachable", "flaky", retryable=True)
        return build_connector(spec)

    config = replace(FAST, connector_factory=factory)
    _, sink = await run(scan_request(fixture_server, (ConnectionKind.PROMETHEUS,)), config=config)
    assert calls == 2 and sink.tasks["collect", "prometheus"] == TaskStatus.SUCCEEDED


async def test_unselected_agents_are_skipped(fixture_server) -> None:
    state, _ = await run(scan_request(fixture_server, agents=[AgentName.METRICS]))
    assert state["plan"] == [AgentName.METRICS]


# --- Aggregation ---


def finding(
    issue="x", resource="demo/api", priority=Priority.LOW, refs=("E-1",), agent=AgentName.METRICS, **extra
) -> Finding:
    return Finding(
        **{
            "issue": issue,
            "agent": agent,
            "category": Category.RELIABILITY,
            "title": f"{issue} on {resource}",
            "description": "d",
            "impact": "i",
            "priority": priority,
            "confidence": 0.9,
            "resource": resource,
            "evidence_refs": list(refs),
            "recommended_action": "Do it.",
            "contributing_agents": [agent],
            **extra,
        }
    )


def test_same_issue_from_two_agents_is_merged() -> None:
    merged = aggregate.merge_findings(
        [
            finding(resource="api", refs=("E-1",), agent=AgentName.BLUEPRINT),
            finding(resource="demo/api", refs=("E-2",), priority=Priority.HIGH, agent=AgentName.RELIABILITY),
        ]
    )
    assert len(merged) == 1
    assert merged[0].priority == Priority.HIGH and set(merged[0].evidence_refs) == {"E-1", "E-2"}
    assert len(merged[0].contributing_agents) == 2


def test_findings_without_valid_evidence_are_dropped() -> None:
    evidence = [series("latency_p95", "api", 1, ref="E-1")]
    kept, notes = aggregate.validate_findings(
        [finding(refs=("E-1", "E-9")), finding("y", refs=("E-9",))], evidence
    )
    assert [f.evidence_refs for f in kept] == [["E-1"]] and len(notes) == 2


def test_conflicting_sources_lower_confidence() -> None:
    evidence = [
        workload("api"),
        series("targets_up", "api", 1, ref="E-1"),
        series("targets_total", "api", 2, ref="E-2"),
    ]
    conflicts = aggregate.find_conflicts(evidence)
    assert len(conflicts) == 1
    result = aggregate.apply_conflicts([finding(refs=("E-1",))], conflicts)[0]
    assert result.confidence == 0.5 and "Conflicting observation" in result.limitations[0]


def test_correlation_needs_a_dependency_and_makes_no_causal_claim() -> None:
    from app.models.domain import BlueprintEdge, BlueprintModel

    findings = [
        finding(resource="web", priority=Priority.HIGH),
        finding(resource="api", priority=Priority.HIGH),
    ]
    ctx = context()
    assert aggregate.correlate(findings, ctx.blueprint, []) == []
    linked = aggregate.correlate(
        findings, BlueprintModel(edges=[BlueprintEdge(source="web", target="api")]), []
    )
    assert "may be contributing" in linked[0].statement and "does not prove" in linked[0].statement
