"""Stores what users say about findings, and what later scans found out about it."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.tables import Evidence, FindingMarkRow, FindingRow, Scan, utcnow
from app.models.domain import EvidenceItem, FindingMark, FindingStatus, FollowUp
from app.orchestration.follow_up import basis_of
from app.security import redact


def _rows(session: Session, environment_id: str, fingerprint: str, since: Any = None) -> list[FindingRow]:
    query = (
        select(FindingRow)
        .join(Scan)
        .where(Scan.environment_id == environment_id, FindingRow.fingerprint == fingerprint)
    )
    if since is not None:
        query = query.where(Scan.created_at >= since)
    return list(session.scalars(query))


def _find(session: Session, environment_id: str, fingerprint: str) -> FindingMarkRow | None:
    return session.scalar(
        select(FindingMarkRow).where(
            FindingMarkRow.environment_id == environment_id, FindingMarkRow.fingerprint == fingerprint
        )
    )


def mark_finding(session: Session, row: FindingRow, status: FindingStatus, note: str) -> None:
    """Remember the user's choice for this problem in this environment. "Open" withdraws an earlier one."""
    environment_id = row.scan.environment_id
    mark = _find(session, environment_id, row.fingerprint)
    details: dict[str, Any] | None = None
    if status == FindingStatus.OPEN:
        if mark:
            session.delete(mark)
    else:
        evidence = session.scalars(
            select(Evidence).where(Evidence.scan_id == row.scan_id, Evidence.ref.in_(row.evidence_refs))
        ).all()
        if mark is None:
            mark = FindingMarkRow(environment_id=environment_id, fingerprint=row.fingerprint)
        mark.title, mark.priority, mark.agent = row.title, row.priority, row.agent
        mark.status = mark.state = status.value
        mark.note, mark.marked_at = redact(note), utcnow()
        mark.basis = basis_of([EvidenceItem.model_validate(e, from_attributes=True) for e in evidence])
        mark.outcome = mark.checked_scan_id = mark.checked_at = None
        session.add(mark)
        details = {"marked_as": status.value, "marked_at": mark.marked_at.isoformat(), "note": mark.note}
    # The same problem may already be listed in newer scans. They must not contradict this one.
    for finding in _rows(session, environment_id, row.fingerprint, since=row.scan.created_at):
        finding.status = status.value
        finding.details = {**finding.details, "mark": details}
    session.flush()


def load_marks(session: Session, environment_id: str) -> list[FindingMark]:
    rows = session.scalars(select(FindingMarkRow).where(FindingMarkRow.environment_id == environment_id))
    return [FindingMark.model_validate(r, from_attributes=True) for r in rows]


def apply_follow_ups(
    session: Session, scan: Scan, loaded: list[FindingMark], follow_ups: list[FollowUp]
) -> None:
    """Write the outcome of a scan to its marks, its own findings and the findings that were marked."""
    results = {f.fingerprint: f for f in follow_ups}
    known = {m.fingerprint: m for m in loaded}
    now = utcnow()
    current = session.scalars(
        select(FindingMarkRow).where(FindingMarkRow.environment_id == scan.environment_id).with_for_update()
    ).all()
    for mark in current:
        rows = _rows(session, scan.environment_id, mark.fingerprint)
        own = [r for r in rows if r.scan_id == scan.id]
        details = {"marked_as": mark.status, "marked_at": mark.marked_at.isoformat(), "note": mark.note}
        before = known.get(mark.fingerprint)
        result = results.get(mark.fingerprint)
        if before is None or before.marked_at != mark.marked_at:
            # Marked while the scan was running, so the scan did not check this. It waits for the next one.
            for finding in own:
                finding.status = mark.state
                finding.details = {**finding.details, "mark": details}
            continue
        if result is None:
            continue
        details |= {
            "outcome": result.outcome.value,
            "message": result.message,
            "scan_id": scan.id,
            "checked_at": now.isoformat(),
        }
        # Findings from before the mark that show it get the outcome too.
        shown = [
            r
            for r in rows
            if r.scan_id != scan.id
            and (r.details.get("mark") or {}).get("marked_at") == mark.marked_at.isoformat()
        ]
        for finding in own + shown:
            finding.status = result.status.value
            finding.details = {**finding.details, "mark": details}
        mark.state, mark.outcome = result.status.value, result.outcome.value
        mark.checked_scan_id, mark.checked_at = scan.id, now
