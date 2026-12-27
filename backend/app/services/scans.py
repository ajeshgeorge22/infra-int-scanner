from __future__ import annotations

import hashlib
from collections import Counter
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, exists, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.tables import (
    Blueprint,
    Connection,
    Evidence,
    FindingRow,
    Report,
    Scan,
    ScanEvent,
    ScanTask,
    utcnow,
)
from app.errors import ConflictError, NotFoundError, ValidationFailedError
from app.models.api import BlueprintOut, EventOut, FindingOut, ScanDetail, ScanIn, ScanOut, TaskOut
from app.models.domain import SETTLED_STATUSES, TERMINAL_STATUSES, AgentName, FindingStatus, ScanStatus
from app.services.blueprints import parse_blueprint, safe_filename
from app.services.connections import get_environment


def store_blueprint(session: Session, filename: str, raw: bytes, settings: Settings) -> BlueprintOut:
    if len(raw) > settings.max_blueprint_bytes:
        raise ValidationFailedError(
            f"Blueprint files can be at most {settings.max_blueprint_bytes // 1000} KB."
        )
    name = safe_filename(filename)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValidationFailedError("The file is not UTF-8 text.") from exc
    if not text.strip() or "\x00" in text:
        raise ValidationFailedError("The file is empty or not a text file.")
    digest = hashlib.sha256(f"{name}\0{text}".encode()).hexdigest()
    existing = session.scalar(select(Blueprint).where(Blueprint.sha256 == digest))
    if existing:  # Uploading the same file twice is harmless.
        return BlueprintOut.model_validate(existing)
    fmt, model = parse_blueprint(name, text)
    row = Blueprint(
        filename=name,
        format=fmt,
        content=text,
        sha256=digest,
        summary={
            "workloads": [c.name for c in model.workloads()][:50],
            "components": len(model.components),
            "relationships": len(model.edges),
            "warnings": model.warnings,
        },
    )
    session.add(row)
    session.flush()
    return BlueprintOut.model_validate(row)


def get_scan(session: Session, scan_id: str) -> Scan:
    row = session.get(Scan, scan_id)
    if row is None:
        raise NotFoundError("That scan does not exist.")
    return row


def scan_out(session: Session, row: Scan) -> ScanOut:
    has_report = session.scalar(select(exists().where(Report.scan_id == row.id)))
    end = row.finished_at or (utcnow() if row.started_at else None)
    values = {f: getattr(row, f) for f in ScanOut.model_fields if hasattr(row, f)}
    values.update(
        environment_name=row.environment.name,
        has_report=bool(has_report),
        duration_seconds=round((end - row.started_at).total_seconds(), 1) if end and row.started_at else None,
    )
    return ScanOut(**values)


def scan_detail(session: Session, row: Scan) -> ScanDetail:
    tasks = session.scalars(select(ScanTask).where(ScanTask.scan_id == row.id).order_by(ScanTask.id)).all()
    events = session.scalars(
        select(ScanEvent).where(ScanEvent.scan_id == row.id).order_by(ScanEvent.id)
    ).all()
    return ScanDetail(
        **scan_out(session, row).model_dump(),
        tasks=[TaskOut.model_validate(t) for t in tasks],
        events=[EventOut.model_validate(e) for e in events],
    )


def create_scan(session: Session, data: ScanIn, settings: Settings) -> ScanOut:
    environment = get_environment(session, data.environment_id)
    if data.time_range_minutes > settings.max_time_range_minutes:
        raise ValidationFailedError(
            f"The time range can be at most {settings.max_time_range_minutes} minutes."
        )
    if len(data.blueprint_ids) > settings.max_blueprints_per_scan:
        raise ValidationFailedError(f"A scan can use at most {settings.max_blueprints_per_scan} blueprints.")
    available = {
        c.id: c
        for c in session.scalars(
            select(Connection).where(
                Connection.environment_id == environment.id, Connection.enabled.is_(True)
            )
        )
    }
    chosen = list(dict.fromkeys(data.connection_ids)) if data.connection_ids is not None else list(available)
    if unknown := [c for c in chosen if c not in available]:
        raise ValidationFailedError(
            "Some selected data sources are disabled or belong to another environment.",
            details={"connection_ids": unknown},
        )
    blueprints = list(dict.fromkeys(data.blueprint_ids))
    found = set(session.scalars(select(Blueprint.id).where(Blueprint.id.in_(blueprints))))
    if missing := [b for b in blueprints if b not in found]:
        raise ValidationFailedError(
            "Some selected blueprints no longer exist.", details={"blueprint_ids": missing}
        )
    if not chosen and not blueprints:
        raise ValidationFailedError("Choose at least one data source or blueprint to scan.")
    end = min(data.window_end or utcnow(), utcnow())
    row = Scan(
        environment_id=environment.id,
        environment=environment,
        window_start=end - timedelta(minutes=data.time_range_minutes),
        window_end=end,
        params={
            "connection_ids": chosen,
            "blueprint_ids": blueprints,
            "agents": [a.value for a in (data.agents or list(AgentName))],
            "profile": data.profile.value,
            "time_range_minutes": data.time_range_minutes,
        },
    )
    session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        raise ConflictError(
            "A scan of this environment is already queued or running.", code="scan_in_progress"
        ) from exc
    session.add(ScanEvent(scan_id=row.id, stage="queued", message="Scan queued."))
    session.flush()
    return scan_out(session, row)


def request_cancel(session: Session, row: Scan) -> ScanOut:
    if ScanStatus(row.status) in TERMINAL_STATUSES:
        raise ConflictError("This scan has already finished.", code="scan_finished")
    row.cancel_requested = True
    if row.status == ScanStatus.QUEUED:
        row.status, row.finished_at = ScanStatus.CANCELLED.value, utcnow()
        session.add(ScanEvent(scan_id=row.id, stage="cancelled", message="Scan cancelled before it started."))
    else:
        session.add(
            ScanEvent(scan_id=row.id, stage="cancelled", level="warning", message="Cancellation requested.")
        )
    session.flush()
    return scan_out(session, row)


def finding_out(row: FindingRow) -> FindingOut:
    details = row.details
    return FindingOut(
        **{f: getattr(row, f) for f in FindingOut.model_fields if hasattr(row, f)},
        environment_id=row.scan.environment_id,
        environment_name=row.scan.environment.name,
        component=row.resource.rsplit("/", 1)[-1],
        facts=details.get("facts", []),
        inferences=details.get("inferences", []),
        limitations=details.get("limitations", []),
        contributing_agents=details.get("contributing_agents", []),
        remediation=details.get("remediation"),
        mark=details.get("mark"),
    )


def purge_expired(session: Session, retention_days: int) -> int:
    """Delete finished scans past the retention period. Children go with them."""
    if retention_days == 0:
        return 0
    result = session.execute(
        delete(Scan).where(
            Scan.status.in_([s.value for s in TERMINAL_STATUSES]),
            Scan.finished_at < utcnow() - timedelta(days=retention_days),
        )
    )
    return result.rowcount or 0  # type: ignore[attr-defined]


# --- Comparison ---

COMPARED_METRICS: dict[str, tuple[str, ...]] = {
    "latency": (
        "latency_p50",
        "latency_p95",
        "latency_p99",
        "upstream_latency_p95",
        "ttft_p95",
        "inference_latency_p95",
    ),
    "errors": ("error_ratio", "connection_errors"),
    "resources": (
        "cpu_saturation",
        "memory_saturation",
        "queue_depth",
        "node_cpu_utilization",
        "node_memory_utilization",
        "node_disk_utilization",
    ),
    "traffic": ("request_rate", "tokens_per_second", "network_receive", "network_transmit"),
}


def compare_scans(session: Session, base_id: str, target_id: str) -> dict[str, Any]:
    if base_id == target_id:
        raise ValidationFailedError("Choose two different scans.")
    base, target = get_scan(session, base_id), get_scan(session, target_id)
    if base.environment_id != target.environment_id:
        raise ValidationFailedError(
            "Only scans of the same environment can be compared.", code="different_environments"
        )
    reports = {
        r.scan_id: r.content
        for r in session.scalars(select(Report).where(Report.scan_id.in_([base_id, target_id])))
    }
    for scan in (base, target):
        if scan.id not in reports:
            raise ConflictError(
                "Both scans need a finished report before they can be compared.", code="report_missing"
            )
    before, after = reports[base_id], reports[target_id]

    notes: list[str] = []
    lengths = [(s.window_end - s.window_start).total_seconds() / 60 for s in (base, target)]
    comparable = max(lengths) / min(lengths) <= 1.5
    if not comparable:
        notes.append(
            f"The time windows differ ({lengths[0]:.0f} and {lengths[1]:.0f} minutes). Averages over different lengths "
            "smooth out peaks differently, so treat metric changes as indicative only."
        )
    if base.window_start < target.window_end and target.window_start < base.window_end:
        notes.append("The time windows overlap, so both scans include some of the same measurements.")
    if base.window_end > target.window_end:
        notes.append(
            "The first scan covers a later period than the second. Swap them for a before-and-after view."
        )

    def sources(report: dict[str, Any]) -> set[str]:
        return {s["name"] for s in report["data_coverage"]["sources"] if s["status"] == "succeeded"}

    agents_after = {a["agent"] for a in after["agents"] if a["status"] == "succeeded"}
    sources_before, sources_after = sources(before), sources(after)
    if sources_before != sources_after:
        difference = ", ".join(sorted(sources_before ^ sources_after))
        notes.append(f"The scans did not use the same data sources. Only one of them has: {difference}.")
    old = {f["fingerprint"]: f for f in before["findings"]}
    new = {f["fingerprint"]: f for f in after["findings"]}
    origin = {e["ref"]: e["connection"] for e in before["evidence"]}

    def rechecked(finding: dict[str, Any]) -> bool:
        """A finding only counts as resolved if the second scan could have found it again."""
        needed = {origin.get(r) for r in finding["evidence_refs"]} - {None}
        return finding["agent"] in agents_after and needed <= sources_after

    def brief(f: dict[str, Any], **extra: Any) -> dict[str, Any]:
        return {k: f[k] for k in ("id", "fingerprint", "title", "category", "priority", "component")} | extra

    gone = [f for key, f in old.items() if key not in new]
    metrics: dict[str, list[dict[str, Any]]] = {}
    values = [
        {(m["metric"], m["title"]): m for s in r["sections"] for m in s["measurements"]}
        for r in (before, after)
    ]
    for group, keys in COMPARED_METRICS.items():
        rows = []
        for key in sorted(set(values[0]) | set(values[1]), key=lambda k: (k[0] or "", k[1])):
            if key[0] not in keys:
                continue
            a, b = values[0].get(key), values[1].get(key)
            ref = a or b or {}
            change = (b["avg"] - a["avg"]) if a and b else None
            rows.append(
                {
                    "metric": key[0],
                    "title": key[1],
                    "component": ref["component"],
                    "unit": ref["unit"],
                    "before": a["avg"] if a else None,
                    "after": b["avg"] if b else None,
                    "change": change,
                    "change_ratio": change / a["avg"]
                    if a and change is not None and abs(a["avg"]) > 1e-9
                    else None,
                }
            )
        metrics[group] = rows

    def health(report: dict[str, Any]) -> dict[str, dict[str, Any]]:
        return {w["name"]: w for w in report["observed_architecture"]["workloads"]}

    wb, wa = health(before), health(after)
    return {
        "base": scan_out(session, base).model_dump(mode="json"),
        "target": scan_out(session, target).model_dump(mode="json"),
        "windows_comparable": comparable,
        "notes": notes,
        "new": [brief(f) for key, f in new.items() if key not in old],
        "resolved": [brief(f) for f in gone if rechecked(f)],
        "not_rechecked": [brief(f) for f in gone if not rechecked(f)],
        "persistent": [brief(new[k], previous_priority=old[k]["priority"]) for k in new if k in old],
        "metrics": metrics,
        "workloads": [
            {
                "name": n,
                "before": {k: wb[n][k] for k in ("ready", "desired", "restarts")} if n in wb else None,
                "after": {k: wa[n][k] for k in ("ready", "desired", "restarts")} if n in wa else None,
            }
            for n in sorted(set(wb) | set(wa))
        ],
    }


# --- Overview ---

KPI_METRICS = (
    "request_rate",
    "error_ratio",
    "latency_p95",
    "queue_depth",
    "ttft_p95",
    "tokens_per_second",
    "startup_delay_p95",
    "rebuffer_ratio",
)
TREND_METRICS = ("cpu_saturation", "memory_saturation", "node_cpu_utilization", "node_memory_utilization")


def overview(session: Session, environment_id: str | None) -> dict[str, Any]:
    scoped = [Scan.environment_id == environment_id] if environment_id else []
    recent = session.scalars(select(Scan).where(*scoped).order_by(Scan.created_at.desc()).limit(6)).all()
    done = [ScanStatus.COMPLETED.value, ScanStatus.PARTIAL.value]
    latest = session.scalar(
        select(Scan).where(*scoped, Scan.status.in_(done)).order_by(Scan.created_at.desc()).limit(1)
    )
    connection_scope = [Connection.environment_id == environment_id] if environment_id else []
    connections = session.scalars(select(Connection).where(*connection_scope)).all()
    result: dict[str, Any] = {
        "connections": {
            "total": len(connections),
            "enabled": sum(c.enabled for c in connections),
            "failing": sum(c.enabled and c.last_test_ok is False for c in connections),
            "environments": len({c.environment_id for c in connections}),
        },
        "recent_scans": [scan_out(session, s).model_dump(mode="json") for s in recent],
        "latest": None,
    }
    if latest is None:
        return result
    report = session.get(Report, latest.id)
    series = session.scalars(
        select(Evidence)
        .where(
            Evidence.scan_id == latest.id,
            Evidence.kind == "timeseries",
            Evidence.metric.in_(KPI_METRICS + TREND_METRICS),
        )
        .order_by(Evidence.id)
    ).all()
    found = session.scalars(select(FindingRow).where(FindingRow.scan_id == latest.id)).all()
    statuses = Counter(f.status for f in found)
    active = [f for f in found if f.status not in SETTLED_STATUSES]
    result["latest"] = {
        "scan": scan_out(session, latest).model_dump(mode="json"),
        "health": report.content["health"] if report else None,
        "infrastructure": report.content["infrastructure_overview"] if report else None,
        "active_findings": len(active),
        "awaiting_check": statuses[FindingStatus.CORRECTED],
        "not_needed": statuses[FindingStatus.NOT_NEEDED],
        "still_present": [
            {"id": f.id, "title": f.title} for f in active if f.status == FindingStatus.REOPENED
        ],
        "nodes": [
            {
                "name": n["name"],
                "status": n["status"],
                "metrics": [m for m in n["metrics"] if m["metric"] in TREND_METRICS],
            }
            for n in (report.content.get("nodes", []) if report else [])
        ],
        "by_priority": dict(Counter(f.priority for f in active)),
        "by_category": dict(Counter(f.category for f in active)),
        "kpis": [
            {
                "metric": e.metric,
                "component": e.resource.rsplit("/", 1)[-1],
                "title": e.title,
                "unit": e.unit,
                "ref": e.ref,
                "recent": e.data["stats"]["recent_avg"],
                "early": e.data["stats"]["early_avg"],
                "points": e.data["points"],
            }
            for e in series
            if e.metric in KPI_METRICS
        ],
        "trends": [
            {
                "metric": e.metric,
                "component": e.resource.rsplit("/", 1)[-1],
                "title": e.title,
                "unit": e.unit,
                "ref": e.ref,
                "points": e.data["points"],
            }
            for e in series
            if e.metric in TREND_METRICS
        ],
    }
    return result


def nodes(session: Session, scan: Scan) -> dict[str, Any]:
    """Statistics per node, with the points of every series for charts."""
    report = session.get(Report, scan.id)
    if report is None:
        raise NotFoundError("This scan has no report yet.", code="report_missing")
    entries = report.content.get("nodes")
    if entries is None:  # Made by a version that did not calculate them.
        return {"scan_id": scan.id, "available": False, "nodes": [], "points": {}, "findings": []}
    refs = {m["ref"] for n in entries for m in n["metrics"]} | {
        w[r]["ref"] for n in entries for w in n["workloads"] for r in ("cpu", "memory") if w[r]
    }
    rows = session.scalars(select(Evidence).where(Evidence.scan_id == scan.id, Evidence.ref.in_(refs)))
    own = {number for n in entries for number in n["findings"]}
    names = {w["name"] for n in entries for w in n["workloads"]}
    findings = session.scalars(
        select(FindingRow).where(FindingRow.scan_id == scan.id).order_by(FindingRow.number)
    ).all()
    return {
        "scan_id": scan.id,
        "available": True,
        "nodes": entries,
        "points": {e.ref: e.data["points"] for e in rows},
        "findings": [
            {k: getattr(f, k) for k in ("id", "number", "title", "priority", "status")}
            | {"component": component}
            for f in findings
            if (component := f.resource.rsplit("/", 1)[-1]) in names or f.number in own
        ],
    }


def infrastructure_map(session: Session, scan: Scan) -> dict[str, Any]:
    """Graph of components. Every node and edge says whether it was observed, declared or both."""
    report = session.get(Report, scan.id)
    if report is None:
        raise NotFoundError("This scan has no report yet.", code="report_missing")
    rows = session.scalars(
        select(Evidence)
        .where(Evidence.scan_id == scan.id, Evidence.kind != "dashboard")
        .order_by(Evidence.id)
    ).all()
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[tuple[str, str, str], dict[str, Any]] = {}

    def node(name: str, kind: str, nature: str, ref: str | None, **data: Any) -> None:
        entry = nodes.setdefault(
            name,
            {
                "id": name,
                "label": name.split(":", 1)[-1],
                "kind": kind,
                "basis": set(),
                "refs": [],
                "data": {},
            },
        )
        entry["basis"].add(nature)
        if ref and ref not in entry["refs"] and len(entry["refs"]) < 12:
            entry["refs"].append(ref)
        entry["data"].update({k: v for k, v in data.items() if v is not None})

    def edge(source: str, target: str, kind: str, nature: str, refs: list[str]) -> None:
        entry = edges.setdefault(
            (source, target, kind),
            {"source": source, "target": target, "kind": kind, "basis": set(), "refs": []},
        )
        entry["basis"].add(nature)
        entry["refs"] += [r for r in refs if r not in entry["refs"]]

    for e in rows:
        name = e.resource.rsplit("/", 1)[-1]
        if e.kind == "workload":
            node(
                name,
                "workload",
                "observed",
                e.ref,
                ready=e.data["ready"],
                desired=e.data["desired"],
                namespace=e.data["namespace"],
                type=e.data["kind"],
            )
            for host in e.data["nodes"]:
                node(f"node:{host}", "node", "observed", None)
                edge(name, f"node:{host}", "runs_on", "observed", [e.ref])
            for service in e.data["services"]:
                node(f"service:{service}", "service", "observed", None)
                edge(f"service:{service}", name, "selects", "observed", [e.ref])
        elif e.kind == "service":
            node(f"service:{name}", "service", "observed", e.ref, type=e.data["type"], ports=e.data["ports"])
        elif e.kind == "node" or (e.kind == "timeseries" and e.resource.startswith("node/")):
            node(f"node:{name}", "node", "observed", e.ref)
        elif e.kind == "timeseries":
            node(name, "workload", "observed", e.ref)
        elif e.kind == "declared_workload":
            node(
                name,
                "workload",
                "declared",
                e.ref,
                declared_replicas=e.data.get("replicas"),
                type=e.data.get("kind"),
            )
    for relation in report.content["observed_architecture"]["relationships"]:
        for end in (relation["source"], relation["target"]):
            if end not in nodes:
                node(end, "workload", relation["nature"], None)
        edge(
            relation["source"],
            relation["target"],
            "depends_on",
            relation["nature"],
            relation["evidence_refs"],
        )
    order = ["critical", "high", "medium", "low", "informational"]
    for f in report.content["findings"]:
        for key in (f["component"], f"node:{f['component']}"):
            if key in nodes:
                data = nodes[key]["data"]
                data["findings"] = data.get("findings", 0) + 1
                data["worst"] = min(data.get("worst", f["priority"]), f["priority"], key=order.index)
    for item in (*nodes.values(), *edges.values()):
        item["basis"] = sorted(item["basis"])
    return {"scan_id": scan.id, "nodes": list(nodes.values()), "edges": list(edges.values())}


def count(session: Session, statement: Any) -> int:
    return session.scalar(select(func.count()).select_from(statement.order_by(None).subquery())) or 0
