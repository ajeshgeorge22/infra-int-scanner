import ast
import re
from pathlib import Path

import pytest
import yaml
from helpers import context, item, series, workload

from app.agents import base
from app.agents.registry import AGENTS
from app.agents.remediation import GUIDES, guide_for, remediation_for
from app.connectors.metric_catalog import BY_KEY
from app.models.domain import AgentName, Category, Finding, Priority

# Codes that the rules put together at run time, so that the source does not show them as text.
COMPOSED = {
    "upstream_latency_high_db",
    "network_transmit_saturated",
    "network_receive_saturated",
    "node_cpu_requests_high",
    "node_memory_requests_high",
    *(
        f"log_{symptom}"
        for symptom in (
            "application_error",
            "timeout",
            "dependency_failure",
            "resource_exhaustion",
            "crash",
            "deployment_failure",
        )
    ),
}


def issue_codes() -> set[str]:
    """Every string in the agents that is spelled like a rule code and reaches a finding."""
    codes = set(COMPOSED)
    for path in Path(base.__file__).parent.glob("*.py"):
        if path.name in ("base.py", "report.py", "remediation.py"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            called = isinstance(node, ast.Call) and getattr(node.func, "id", "") == "make_finding"
            if called and isinstance(node.args[1], ast.Constant):
                codes.add(node.args[1].value)
            if isinstance(node, ast.keyword) and node.arg == "issue" and isinstance(node.value, ast.Constant):
                codes.add(node.value.value)
            if isinstance(node, ast.Tuple):  # Rows such as ("node_disk_high", "High disk use", ...).
                texts = [
                    e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)
                ]
                if any(" " in t for t in texts):
                    codes |= {t for t in texts if re.fullmatch(r"[a-z]+(_[a-z]+)+", t)} - set(BY_KEY)
    return codes - {"upstream_latency_high_"}


def finding(issue: str, resource: str, **extra) -> Finding:
    return Finding(
        **{
            "issue": issue,
            "agent": AgentName.METRICS,
            "category": Category.CAPACITY,
            "title": "t",
            "description": "d",
            "impact": "i",
            "priority": Priority.HIGH,
            "confidence": 0.9,
            "resource": resource,
            "recommended_action": "act",
            **extra,
        }
    )


def test_every_rule_has_a_guide() -> None:
    codes = issue_codes()
    assert len(codes) > 50 and {"cpu_saturated", "volume_mount_failed", "packet_loss"} <= codes
    assert {c for c in codes if guide_for(c) is None} == set()


@pytest.mark.parametrize("code", sorted(GUIDES))
def test_guides_are_complete(code) -> None:
    guide = GUIDES[code]
    assert len(guide.steps) >= 2 and guide.optimization and guide.verify
    for command in guide.commands:  # Only checks: nothing that a person copies may change a system.
        assert command.split()[:2][0] == "kubectl"
        assert command.split()[1] in ("get", "describe", "logs", "top", "rollout")
        assert "rollout" not in command or "rollout history" in command


async def test_findings_of_a_scan_carry_their_guide(fixture_server) -> None:
    from helpers import RecordingSink, scan_request

    from app.llm.mock import MockProvider
    from app.orchestration.graph import Supervisor
    from app.services.markdown import render_markdown

    fixture_server.scenario = "degraded"
    state = await Supervisor(RecordingSink(), MockProvider()).run({"request": scan_request(fixture_server)})
    report = state["report"]
    assert all(guide_for(f["issue"]) and f["remediation"]["steps"] for f in report["findings"])
    for f in report["findings"]:
        if f["remediation"]["example"]:
            assert yaml.safe_load(f["remediation"]["example"])["metadata"]["namespace"] == "demo"
    markdown = render_markdown(report)
    assert markdown.count("**How to correct it.**") == len(report["findings"])
    assert "```yaml" in markdown and "**Done when.**" in markdown


def test_new_limit_is_calculated_from_the_peak() -> None:
    container = {
        "name": "app",
        "image": "x:1",
        "cpu_limit": 0.5,
        "memory_limit": 256 * 2**20,
        "readiness_probe": True,
        "liveness_probe": True,
    }
    ctx = context(workload("api", containers=[container]), series("memory_saturation", "api", 0.9))
    guide = remediation_for(finding("memory_near_limit", "api"), ctx)
    template = yaml.safe_load(guide.example)["spec"]["template"]["spec"]
    # 256 MiB x 0.9 / 0.6 = 384 MiB
    assert template["containers"][0]["resources"]["limits"]["memory"] == "384Mi"
    assert "90.0%" in guide.example_notes[0] and "256.0 MiB" in guide.example_notes[0]
    assert "kubectl describe deployment/api -n demo" in guide.commands

    guide = remediation_for(
        finding("cpu_saturated", "api"), context(workload("api"), series("cpu_saturation", "api", 0.95))
    )
    assert yaml.safe_load(guide.example)["spec"]["replicas"] == 4  # 2 x 0.95 / 0.6, rounded up
    assert any("real demand may be higher" in n for n in guide.example_notes)

    guide = remediation_for(
        finding("cpu_saturated", "api"), context(workload("api"), series("cpu_saturation", "api", 0.8))
    )
    assert not any("real demand" in n for n in guide.example_notes)  # Not throttled, so use shows the demand.


def test_limits_come_from_measured_use_per_replica() -> None:
    mib = 2**20
    ctx = context(
        workload("api"), series("cpu_usage", "api", 0.2), series("memory_usage", "api", float(200 * mib))
    )
    guide = remediation_for(finding("missing_limits", "demo/api"), ctx)
    resources = yaml.safe_load(guide.example)["spec"]["template"]["spec"]["containers"][0]["resources"]
    assert resources == {
        "requests": {"cpu": "100m", "memory": "128Mi"},
        "limits": {"cpu": "200m", "memory": "208Mi"},
    }
    without = remediation_for(finding("missing_limits", "demo/api"), context(workload("api")))
    assert without.example is None and without.steps  # No measurement, so no figures.


def test_no_kubernetes_examples_without_kubernetes() -> None:
    ctx = context(series("cpu_saturation", "api", 0.95), sources={"prometheus"})
    guide = remediation_for(finding("cpu_saturated", "api"), ctx)
    assert guide.steps and guide.example is None and guide.commands == []


@pytest.mark.parametrize("name", ["api; rm -rf ~", "api$(id)", "api`id`", "api\nb", "-n", "API"])
def test_unusual_names_never_reach_commands(name) -> None:
    ctx = context(workload("api"), item("node", f"node/{name}", {}))
    for resource in (name, f"node/{name}", f"{name}/claim"):
        for issue in ("cpu_saturated", "node_cpu_high", "volume_not_bound"):
            guide = remediation_for(finding(issue, resource), ctx)
            assert guide.commands == [] and guide.example is None


def test_rules_and_guides_agree_for_nodes() -> None:
    state = {
        "conditions": {"Ready": "False"},
        "allocatable_cpu": 4,
        "allocatable_memory": 1,
        "requested_cpu": 1,
        "requested_memory": 0,
        "requests_scope": [],
        "usage": None,
        "unschedulable": False,
        "kubelet": None,
    }
    ctx = context(item("node", "node/n1", state))
    found = AGENTS[AgentName.KUBERNETES].analyze(ctx).findings[0]
    assert "kubectl describe node n1" in remediation_for(found, ctx).commands
