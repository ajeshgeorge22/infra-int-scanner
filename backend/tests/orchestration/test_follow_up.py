from datetime import timedelta

import pytest
from helpers import END, START, item, series, workload

from app.agents.report import _marks_summary
from app.models.domain import (
    AgentName,
    AgentOutput,
    Category,
    Finding,
    FindingMark,
    FindingStatus,
    Nature,
    Priority,
    TaskStatus,
)
from app.orchestration.follow_up import basis_of, check_marks
from app.orchestration.state import ScanRequest, SourceReport

PROMETHEUS = SourceReport(connection_id="p", name="p", kind="prometheus", status=TaskStatus.SUCCEEDED)
METRICS = AgentOutput(agent=AgentName.METRICS)
CPU = series("cpu_saturation", "api", 0.95)


def finding(priority: Priority = Priority.HIGH) -> Finding:
    return Finding(
        issue="cpu_saturated",
        agent=AgentName.METRICS,
        category=Category.CAPACITY,
        title="High CPU use on api",
        description="d",
        impact="i",
        priority=priority,
        confidence=0.9,
        resource="api",
        recommended_action="act",
    )


def mark(status="corrected", state=None, **extra) -> FindingMark:
    return FindingMark(
        **{
            "fingerprint": "cpu_saturated:api",
            "title": "High CPU use on api",
            "status": status,
            "state": state or status,
            "priority": Priority.HIGH,
            "agent": AgentName.METRICS,
            "marked_at": START - timedelta(minutes=5),
            "basis": basis_of([CPU]),
            **extra,
        }
    )


def check(entry, findings=(), evidence=(CPU,), sources=(PROMETHEUS,), outputs=(METRICS,)):
    request = ScanRequest(
        scan_id="s",
        environment_id="e",
        environment_name="E",
        window_start=START,
        window_end=END,
        marks=[entry],
    )
    results = check_marks(request, list(findings), list(evidence), list(sources), list(outputs))
    return (results[0].outcome.value, results[0].status.value) if results else None


def test_corrected_finding_that_is_still_there_is_reported_every_time() -> None:
    assert check(mark(), [finding()]) == ("still_present", "reopened")
    assert check(mark(state="reopened"), [finding()]) == ("still_present", "reopened")


def test_corrected_finding_is_confirmed_only_when_the_same_data_was_seen() -> None:
    assert check(mark()) == ("confirmed", "confirmed")
    assert check(mark(state="reopened")) == ("confirmed", "confirmed")
    assert check(mark(), evidence=()) == ("not_checked", "corrected")
    assert check(mark(), evidence=[series("cpu_saturation", "other", 0.1)]) == ("not_checked", "corrected")
    failed = PROMETHEUS.model_copy(update={"status": TaskStatus.FAILED})
    assert check(mark(), sources=[failed]) == ("not_checked", "corrected")
    assert check(mark(), outputs=[AgentOutput(agent=AgentName.METRICS, status=TaskStatus.FAILED)]) == (
        "not_checked",
        "corrected",
    )
    assert check(mark(), outputs=[]) == ("not_checked", "corrected")


def test_declared_problem_needs_a_blueprint_to_be_confirmed() -> None:
    declared = item("declared_workload", "api", {}).model_copy(update={"nature": Nature.DECLARED})
    entry = mark(agent=AgentName.BLUEPRINT, basis=basis_of([declared]))
    outputs = [AgentOutput(agent=AgentName.BLUEPRINT)]
    assert check(entry, outputs=outputs) == ("not_checked", "corrected")
    assert check(entry, evidence=[declared], outputs=outputs) == ("confirmed", "confirmed")


def test_removed_workload_counts_as_fixed_when_kubernetes_was_read() -> None:
    entry = mark(agent=AgentName.KUBERNETES, basis=basis_of([workload("api")]))
    outputs = [AgentOutput(agent=AgentName.KUBERNETES)]
    kubernetes = PROMETHEUS.model_copy(update={"kind": "kubernetes"})
    assert check(entry, evidence=[], sources=[kubernetes], outputs=outputs) == ("confirmed", "confirmed")
    assert check(entry, evidence=[], sources=[PROMETHEUS], outputs=outputs) == ("not_checked", "corrected")


def test_fix_that_did_not_last_is_reported() -> None:
    assert check(mark(state="confirmed"), [finding()]) == ("returned", "reopened")
    assert check(mark(state="confirmed")) is None


def test_old_data_cannot_judge_a_newer_mark() -> None:
    later = {"marked_at": END + timedelta(minutes=1)}
    assert check(mark(**later), [finding()]) == ("not_checked", "corrected")
    assert check(mark(**later)) == ("not_checked", "corrected")
    assert check(mark("not_needed", **later)) is None


def test_overlap_with_the_time_before_the_mark_is_pointed_out() -> None:
    def message(marked_at):
        request = ScanRequest(
            scan_id="s",
            environment_id="e",
            environment_name="E",
            window_start=START,
            window_end=END,
            marks=[mark(marked_at=marked_at)],
        )
        return check_marks(request, [finding()], [CPU], [PROMETHEUS], [METRICS])[0].message

    assert "Scan again" in message(START + timedelta(minutes=5))
    assert "Scan again" not in message(START - timedelta(minutes=5))


def test_not_needed_stays_unless_it_becomes_more_urgent() -> None:
    assert check(mark("not_needed"), [finding()]) == ("still_not_needed", "not_needed")
    assert check(mark("not_needed", priority=Priority.CRITICAL), [finding()]) == (
        "still_not_needed",
        "not_needed",
    )
    urgent = mark("not_needed", priority=Priority.MEDIUM)
    assert check(urgent, [finding()]) == ("more_urgent", "reopened")
    assert check(mark("not_needed", state="reopened"), [finding()]) == ("still_not_needed", "not_needed")
    assert check(mark("not_needed")) == ("gone", "not_needed")
    assert check(mark("not_needed", outcome="gone")) is None


def test_acknowledged_carries_over() -> None:
    assert check(mark("acknowledged"), [finding()]) == ("known", "acknowledged")
    assert check(mark("acknowledged")) is None


@pytest.mark.parametrize(
    ("entry", "findings", "text"),
    [
        (mark(), [finding()], "Still present although marked as corrected: High CPU use on api."),
        (mark(), [], "1 correction was confirmed."),
        (mark("not_needed"), [finding()], ""),
    ],
)
def test_summary_names_failed_corrections(entry, findings, text) -> None:
    request = ScanRequest(
        scan_id="s",
        environment_id="e",
        environment_name="E",
        window_start=START,
        window_end=END,
        marks=[entry],
    )
    results = check_marks(request, findings, [CPU], [PROMETHEUS], [METRICS])
    assert _marks_summary({"follow_ups": results}).strip() == text


def test_statuses_that_users_can_set_are_a_subset() -> None:
    from typing import get_args

    from app.models.api import FindingPatch

    allowed = set(get_args(FindingPatch.model_fields["status"].annotation))
    assert allowed == {"open", "acknowledged", "corrected", "not_needed"} < {s.value for s in FindingStatus}
