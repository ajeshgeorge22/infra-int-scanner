"""Checks what a user marked against what the scan found. Pure functions, no I/O and no LLM.

A mark never hides a problem: a finding marked as corrected is reported again while it is still there, and it only
counts as fixed when the scan looked at the same data and did not find it.
"""

from __future__ import annotations

from app.models.domain import (
    PRIORITY_ORDER,
    AgentName,
    AgentOutput,
    EvidenceItem,
    Finding,
    FindingMark,
    FindingStatus,
    FollowUp,
    FollowUpOutcome,
    Nature,
    TaskStatus,
)
from app.orchestration.state import ScanRequest, SourceReport

_Status = FindingStatus
_Outcome = FollowUpOutcome
_TOO_EARLY = "The scan covers a time before it was marked. The next scan will check it."


def basis_of(evidence: list[EvidenceItem]) -> list[dict[str, str | None]]:
    """What a later scan has to look at again before it can call a finding fixed."""
    return [
        {
            "kind": e.kind,
            "metric": e.metric,
            "component": e.component,
            "source": e.provenance.source.value,
            "nature": e.nature.value,
        }
        for e in evidence
    ]


def not_checked_because(
    mark: FindingMark, evidence: list[EvidenceItem], sources: list[SourceReport], outputs: list[AgentOutput]
) -> str | None:
    """Why this scan could not have found the problem again, or None when it could."""
    if not any(o.agent == mark.agent and o.status == TaskStatus.SUCCEEDED for o in outputs):
        return f"The {AgentName(mark.agent).label} agent, which found it, gave no result in this scan."
    working = {s.kind for s in sources if s.status == TaskStatus.SUCCEEDED}
    series = {(e.metric, e.component) for e in evidence if e.kind == "timeseries"}
    for basis in mark.basis:
        if basis["nature"] == Nature.DECLARED:
            if not any(e.nature == Nature.DECLARED for e in evidence):
                return "It came from a blueprint, and this scan did not use one."
        elif basis["source"] not in working:
            return f"No {str(basis['source']).capitalize()} data source was read in this scan."
        elif basis["kind"] == "timeseries" and (basis["metric"], basis["component"]) not in series:
            return f"The measurements it was based on are missing for {basis['component']}."
    return None


def check_marks(
    request: ScanRequest,
    findings: list[Finding],
    evidence: list[EvidenceItem],
    sources: list[SourceReport],
    outputs: list[AgentOutput],
) -> list[FollowUp]:
    present = {f.fingerprint: f for f in findings}
    results = []
    for mark in sorted(request.marks, key=lambda m: (PRIORITY_ORDER[m.priority], m.title)):
        result = _check(mark, present.get(mark.fingerprint), request, evidence, sources, outputs)
        if result:
            results.append(result)
    return results


def _check(
    mark: FindingMark,
    finding: Finding | None,
    request: ScanRequest,
    evidence: list[EvidenceItem],
    sources: list[SourceReport],
    outputs: list[AgentOutput],
) -> FollowUp | None:
    def result(outcome: FollowUpOutcome, status: FindingStatus, message: str) -> FollowUp:
        return FollowUp(
            fingerprint=mark.fingerprint,
            title=finding.title if finding else mark.title,
            component=mark.fingerprint.rsplit(":", 1)[-1],
            marked_as=mark.status,
            marked_at=mark.marked_at,
            note=mark.note,
            outcome=outcome,
            status=status,
            message=message,
        )

    corrected = mark.status == _Status.CORRECTED
    if finding:
        if mark.status == _Status.ACKNOWLEDGED:
            return result(_Outcome.KNOWN, mark.status, "Acknowledged earlier and still present.")
        if mark.status == _Status.NOT_NEEDED:
            if PRIORITY_ORDER[finding.priority] < PRIORITY_ORDER[mark.priority]:
                return result(
                    _Outcome.MORE_URGENT,
                    _Status.REOPENED,
                    f"Marked as not needed when its priority was {mark.priority.value}. It is {finding.priority.value} now, "
                    "so it is open again.",
                )
            return result(
                _Outcome.STILL_NOT_NEEDED, mark.status, "Still present. It stays marked as not needed."
            )
        if request.window_end <= mark.marked_at:
            return result(_Outcome.NOT_CHECKED, mark.state, _TOO_EARLY)
        if mark.state == _Status.CONFIRMED:
            return result(
                _Outcome.RETURNED, _Status.REOPENED, "An earlier scan confirmed it as fixed. It is back."
            )
        text = "Marked as corrected, but this scan found it again."
        if request.window_start < mark.marked_at:
            text += (
                " Part of the scanned time is before it was marked, so the cause may already be fixed. Scan again once the "
                "time range starts after the correction."
            )
        return result(_Outcome.STILL_PRESENT, _Status.REOPENED, text)

    if mark.status == _Status.ACKNOWLEDGED or mark.state == _Status.CONFIRMED:
        return None
    if request.window_end <= mark.marked_at:
        # The data is older than the mark, so it cannot say anything about the change.
        return result(_Outcome.NOT_CHECKED, mark.state, _TOO_EARLY) if corrected else None
    if reason := not_checked_because(mark, evidence, sources, outputs):
        return result(_Outcome.NOT_CHECKED, mark.state, reason) if corrected else None
    if corrected:
        return result(
            _Outcome.CONFIRMED,
            _Status.CONFIRMED,
            "This scan looked at the same data and did not find it again.",
        )
    if mark.outcome == _Outcome.GONE:  # Reported once already.
        return None
    return result(_Outcome.GONE, mark.status, "No longer found.")
