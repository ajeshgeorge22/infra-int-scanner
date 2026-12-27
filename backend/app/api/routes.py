from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from datetime import timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, File, Header, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import case, func, or_, select
from sqlalchemy import text as sql
from sqlalchemy.orm import Session, defer

from app.agents.registry import AGENTS
from app.config import Settings
from app.connectors.metric_catalog import CATALOG
from app.connectors.registry import CONNECTORS
from app.database.session import Database
from app.database.tables import (
    Blueprint,
    Connection,
    Environment,
    Evidence,
    FindingRow,
    Report,
    Scan,
    ScanEvent,
    Worker,
    utcnow,
)
from app.errors import ConflictError, NotFoundError
from app.llm.factory import ProviderSettings
from app.models.api import (
    BlueprintOut,
    ConnectionIn,
    ConnectionOut,
    ConnectionPatch,
    EnvironmentIn,
    EnvironmentOut,
    EventOut,
    EvidenceOut,
    FindingOut,
    FindingPatch,
    Page,
    ScanDetail,
    ScanIn,
    ScanOut,
)
from app.models.domain import TERMINAL_STATUSES, Category, ConnectionTest, FindingStatus, Priority, ScanStatus
from app.models.policy import PRIORITY_CRITERIA
from app.security import SecretBox
from app.services import connections as conn
from app.services import marks, scans
from app.services import provider as llm
from app.services.markdown import render_markdown


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_box(request: Request) -> SecretBox:
    return request.app.state.box


def get_session(db: Annotated[Database, Depends(get_db)]) -> Iterator[Session]:
    with db.session() as session:
        yield session


# scope="function" commits before the response is sent, so a client can read its own write.
SessionDep = Annotated[Session, Depends(get_session, scope="function")]
DbDep = Annotated[Database, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_app_settings)]
BoxDep = Annotated[SecretBox, Depends(get_box)]

health_router = APIRouter(tags=["health"])
router = APIRouter(prefix="/api/v1")


@health_router.get("/health", summary="Process is up")
def health() -> dict[str, str]:
    return {"status": "ok"}


@health_router.get("/ready", summary="Dependencies are usable")
def ready(db: DbDep) -> JSONResponse:
    checks: dict[str, str] = {}
    try:
        with db.session() as session:
            session.execute(sql("SELECT 1"))
        checks["database"] = "ok"
        checks["migrations"] = db.pending_migration() or "ok"
        if checks["migrations"] == "ok":
            with db.session() as session:
                alive = session.scalar(
                    select(func.count())
                    .select_from(Worker)
                    .where(Worker.heartbeat_at > utcnow() - timedelta(seconds=45))
                )
            # Reported but not required: without a worker, scans queue and the rest still works.
            checks["worker"] = "ok" if alive else "no active worker; scans will stay queued"
    except Exception:
        checks["database"] = "unreachable"
    ok = checks.get("database") == "ok" and checks.get("migrations") == "ok"
    return JSONResponse(
        {"status": "ready" if ok else "not_ready", "checks": checks}, status_code=200 if ok else 503
    )


# --- Reference data ---


@router.get("/meta", tags=["reference"], summary="Agents, connector types, metrics and priority definitions")
def meta() -> dict[str, Any]:
    return {
        "agents": [{"name": a.name.value, "title": a.title, "focus": a.focus} for a in AGENTS.values()],
        "connectors": [
            {
                "kind": k.value,
                "schema": c.config_model.model_json_schema(),
                "secret_fields": list(c.secret_fields),
            }
            for k, c in CONNECTORS.items()
        ],
        "metrics": [
            {"key": m.key, "title": m.title, "unit": m.unit, "family": m.family, "queries": list(m.queries)}
            for m in CATALOG
        ],
        "priorities": {p.value: text for p, text in PRIORITY_CRITERIA.items()},
        "categories": [c.value for c in Category],
    }


# --- Environments ---


@router.get("/environments", tags=["environments"])
def list_environments(session: SessionDep) -> list[EnvironmentOut]:
    return [
        conn.environment_out(session, e)
        for e in session.scalars(select(Environment).order_by(Environment.name))
    ]


@router.post("/environments", tags=["environments"], status_code=201)
def create_environment(data: EnvironmentIn, session: SessionDep) -> EnvironmentOut:
    return conn.save_environment(session, data)


@router.put("/environments/{environment_id}", tags=["environments"])
def update_environment(environment_id: str, data: EnvironmentIn, session: SessionDep) -> EnvironmentOut:
    return conn.save_environment(session, data, conn.get_environment(session, environment_id))


@router.delete(
    "/environments/{environment_id}",
    tags=["environments"],
    status_code=204,
    summary="Delete an environment with its connections and scans",
)
def delete_environment(environment_id: str, session: SessionDep) -> Response:
    row = conn.get_environment(session, environment_id)
    running = session.scalar(
        select(Scan.id).where(Scan.environment_id == row.id, Scan.status == ScanStatus.RUNNING.value).limit(1)
    )
    if running:
        raise ConflictError(
            "Cancel the running scan before deleting this environment.", code="scan_in_progress"
        )
    session.delete(row)
    return Response(status_code=204)


# --- Connections ---


@router.get("/connections", tags=["connections"])
def list_connections(session: SessionDep, environment_id: str | None = None) -> list[ConnectionOut]:
    query = select(Connection).order_by(Connection.name)
    if environment_id:
        query = query.where(Connection.environment_id == environment_id)
    return [conn.connection_out(c) for c in session.scalars(query)]


@router.post("/connections", tags=["connections"], status_code=201)
def create_connection(data: ConnectionIn, session: SessionDep, box: BoxDep) -> ConnectionOut:
    return conn.create_connection(session, box, data)


@router.patch("/connections/{connection_id}", tags=["connections"])
def update_connection(
    connection_id: str, data: ConnectionPatch, session: SessionDep, box: BoxDep
) -> ConnectionOut:
    return conn.update_connection(session, box, conn.get_connection(session, connection_id), data)


@router.delete("/connections/{connection_id}", tags=["connections"], status_code=204)
def delete_connection(connection_id: str, session: SessionDep) -> Response:
    session.delete(conn.get_connection(session, connection_id))
    return Response(status_code=204)


@router.post("/connections/{connection_id}/test", tags=["connections"])
async def test_connection(connection_id: str, db: DbDep, box: BoxDep) -> ConnectionTest:
    def load() -> Any:
        with db.session() as session:
            return conn.to_spec(conn.get_connection(session, connection_id), box)

    def save(result: ConnectionTest) -> None:
        with db.session() as session:
            conn.record_test(session, connection_id, result)

    # No database connection is held while waiting on the remote server.
    result = await conn.run_test(await asyncio.to_thread(load))
    await asyncio.to_thread(save, result)
    return result


# --- Blueprints ---


@router.get("/blueprints", tags=["blueprints"])
def list_blueprints(session: SessionDep) -> list[BlueprintOut]:
    query = select(Blueprint).options(defer(Blueprint.content)).order_by(Blueprint.created_at.desc())
    return [BlueprintOut.model_validate(b) for b in session.scalars(query)]


@router.post("/blueprints", tags=["blueprints"], status_code=201)
def upload_blueprint(
    session: SessionDep, settings: SettingsDep, file: Annotated[UploadFile, File()]
) -> BlueprintOut:
    raw = file.file.read(settings.max_blueprint_bytes + 1)
    return scans.store_blueprint(session, file.filename or "", raw, settings)


@router.delete("/blueprints/{blueprint_id}", tags=["blueprints"], status_code=204)
def delete_blueprint(blueprint_id: str, session: SessionDep) -> Response:
    row = session.get(Blueprint, blueprint_id)
    if row is None:
        raise NotFoundError("That blueprint does not exist.")
    session.delete(row)
    return Response(status_code=204)


# --- Scans ---


@router.post("/scans", tags=["scans"], status_code=202)
def create_scan(data: ScanIn, session: SessionDep, settings: SettingsDep) -> ScanOut:
    return scans.create_scan(session, data, settings)


def _duration(session: Session) -> Any:
    if (
        session.get_bind().dialect.name == "sqlite"
    ):  # Timestamps are text there, so they cannot be subtracted.
        return func.julianday(Scan.finished_at) - func.julianday(Scan.started_at)
    return Scan.finished_at - Scan.started_at


@router.get("/scans", tags=["scans"])
def list_scans(
    session: SessionDep,
    environment_id: str | None = None,
    status: ScanStatus | None = None,
    sort: Literal["created_at", "status", "duration"] = "created_at",
    order: Literal["asc", "desc"] = "desc",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[ScanOut]:
    query = select(Scan)
    if environment_id:
        query = query.where(Scan.environment_id == environment_id)
    if status:
        query = query.where(Scan.status == status.value)
    column: Any = {
        "created_at": Scan.created_at,
        "status": Scan.status,
        "duration": _duration(session),
    }[sort]
    # Scans that have not finished have no duration and always come last.
    ordered = query.order_by((column.asc() if order == "asc" else column.desc()).nulls_last(), Scan.id)
    rows = session.scalars(ordered.limit(limit).offset(offset)).all()
    return Page(
        items=[scans.scan_out(session, s) for s in rows],
        total=scans.count(session, query.with_only_columns(Scan.id)),
    )


@router.get("/scans/compare", tags=["scans"], summary="Compare two scans of one environment")
def compare(session: SessionDep, base: str, target: str) -> dict[str, Any]:
    return scans.compare_scans(session, base, target)


@router.get("/scans/{scan_id}", tags=["scans"])
def get_scan(scan_id: str, session: SessionDep) -> ScanDetail:
    return scans.scan_detail(session, scans.get_scan(session, scan_id))


@router.post("/scans/{scan_id}/cancel", tags=["scans"])
def cancel_scan(scan_id: str, session: SessionDep) -> ScanOut:
    return scans.request_cancel(session, scans.get_scan(session, scan_id))


@router.get("/scans/{scan_id}/events", tags=["scans"], summary="Live progress as server-sent events")
async def scan_events(
    scan_id: str, request: Request, db: DbDep, last_event_id: Annotated[str | None, Header()] = None
) -> StreamingResponse:
    after = int(last_event_id) if last_event_id and last_event_id.isdigit() else 0

    def poll(last: int) -> tuple[str, list[EventOut]]:
        with db.session() as session:
            # Status first: anything written before a terminal status is then sure to be in the events.
            status = scans.get_scan(session, scan_id).status
            rows = session.scalars(
                select(ScanEvent)
                .where(ScanEvent.scan_id == scan_id, ScanEvent.id > last)
                .order_by(ScanEvent.id)
            )
            return status, [EventOut.model_validate(e) for e in rows]

    first = await asyncio.to_thread(poll, after)

    async def stream() -> AsyncIterator[str]:
        nonlocal after
        status, events = first
        while True:
            for event in events:
                after = event.id
                yield f"id: {event.id}\nevent: progress\ndata: {event.model_dump_json()}\n\n"
            if ScanStatus(status) in TERMINAL_STATUSES:
                yield f"event: done\ndata: {json.dumps({'status': status})}\n\n"
                return
            yield ": keep-alive\n\n"
            await asyncio.sleep(1)
            if await request.is_disconnected():
                return
            status, events = await asyncio.to_thread(poll, after)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/scans/{scan_id}/evidence", tags=["scans"])
def scan_evidence(
    scan_id: str,
    session: SessionDep,
    ref: Annotated[list[str] | None, Query(max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[EvidenceOut]:
    scans.get_scan(session, scan_id)
    query = select(Evidence).where(Evidence.scan_id == scan_id)
    if ref:
        query = query.where(Evidence.ref.in_(ref))
    rows = session.scalars(query.order_by(Evidence.id).limit(limit).offset(offset))
    return Page(
        items=[EvidenceOut.model_validate(e) for e in rows],
        total=scans.count(session, query.with_only_columns(Evidence.id)),
    )


@router.get("/scans/{scan_id}/nodes", tags=["scans"], summary="Statistics per node")
def scan_nodes(scan_id: str, session: SessionDep) -> dict[str, Any]:
    return scans.nodes(session, scans.get_scan(session, scan_id))


@router.get("/scans/{scan_id}/map", tags=["scans"], summary="Observed and declared topology")
def scan_map(scan_id: str, session: SessionDep) -> dict[str, Any]:
    return scans.infrastructure_map(session, scans.get_scan(session, scan_id))


@router.get("/scans/{scan_id}/report", tags=["reports"], response_model=None)
def scan_report(
    scan_id: str, session: SessionDep, format: Literal["json", "markdown"] = "json", download: bool = False
) -> Response:
    scans.get_scan(session, scan_id)
    report = session.get(Report, scan_id)
    if report is None:
        raise NotFoundError(
            "This scan has no report. It may still be running, or it failed.", code="report_missing"
        )
    suffix = "json" if format == "json" else "md"
    headers = (
        {"Content-Disposition": f'attachment; filename="report-{scan_id[:8]}.{suffix}"'} if download else {}
    )
    if format == "json":
        return JSONResponse(report.content, headers=headers)
    return Response(
        render_markdown(report.content), media_type="text/markdown; charset=utf-8", headers=headers
    )


# --- Findings ---

_PRIORITY_RANK = case({p.value: i for i, p in enumerate(Priority)}, value=FindingRow.priority, else_=99)


@router.get("/findings", tags=["findings"])
def list_findings(
    session: SessionDep,
    scan_id: str | None = None,
    environment_id: str | None = None,
    category: Category | None = None,
    priority: Priority | None = None,
    status: FindingStatus | None = None,
    resource: Annotated[str | None, Query(max_length=200)] = None,
    min_confidence: Annotated[float, Query(ge=0, le=1)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Page[FindingOut]:
    query = select(FindingRow).join(Scan)
    if scan_id:
        query = query.where(FindingRow.scan_id == scan_id)
    if environment_id:
        query = query.where(Scan.environment_id == environment_id)
    if category:
        query = query.where(FindingRow.category == category.value)
    if priority:
        query = query.where(FindingRow.priority == priority.value)
    if status:
        query = query.where(FindingRow.status == status.value)
    if resource:
        query = query.where(or_(FindingRow.resource.icontains(resource, autoescape=True)))
    if min_confidence:
        query = query.where(FindingRow.confidence >= min_confidence)
    rows = session.scalars(
        query.order_by(Scan.created_at.desc(), _PRIORITY_RANK, FindingRow.number).limit(limit).offset(offset)
    ).all()
    return Page(
        items=[scans.finding_out(f) for f in rows],
        total=scans.count(session, query.with_only_columns(FindingRow.id)),
    )


@router.patch("/findings/{finding_id}", tags=["findings"], summary="Mark a finding or open it again")
def update_finding(finding_id: str, data: FindingPatch, session: SessionDep) -> FindingOut:
    row = session.get(FindingRow, finding_id)
    if row is None:
        raise NotFoundError("That finding does not exist.")
    marks.mark_finding(session, row, FindingStatus(data.status), data.note)
    return scans.finding_out(row)


# --- Overview and provider ---


@router.get("/overview", tags=["overview"])
def get_overview(session: SessionDep, environment_id: str | None = None) -> dict[str, Any]:
    return scans.overview(session, environment_id)


@router.get("/provider", tags=["provider"], summary="LLM provider status, without credentials")
def get_provider(session: SessionDep, settings: SettingsDep) -> dict[str, Any]:
    return llm.provider_status(session, settings)


@router.put("/provider", tags=["provider"])
def put_provider(data: ProviderSettings, session: SessionDep, settings: SettingsDep) -> dict[str, Any]:
    llm.save_settings(session, data, settings)
    session.flush()
    return llm.provider_status(session, settings)


@router.post("/provider/test", tags=["provider"], summary="Send a request without scan data")
async def test_provider(data: ProviderSettings, settings: SettingsDep) -> dict[str, Any]:
    return await llm.check_provider(data, settings)
