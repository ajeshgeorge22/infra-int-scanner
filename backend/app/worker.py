"""Scan worker. PostgreSQL is the queue: a claim is an UPDATE guarded by SKIP LOCKED.

Run with: python -m app.worker
"""

from __future__ import annotations

import asyncio
import os
import signal
import socket
import uuid
from collections import Counter
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select, update

from app.config import Settings, get_settings
from app.database.session import Database
from app.database.tables import (
    Blueprint,
    Connection,
    Evidence,
    FindingRow,
    RecommendationRow,
    Report,
    Scan,
    ScanEvent,
    ScanTask,
    Worker,
    utcnow,
)
from app.errors import AppError
from app.llm.factory import build_provider
from app.logging import configure_logging, get_logger
from app.models.domain import AgentName, EvidenceItem, LLMUsage, ScanStatus, TaskStatus, WorkloadProfile
from app.models.policy import AnalysisPolicy
from app.orchestration.graph import Supervisor, SupervisorConfig
from app.orchestration.state import BlueprintInput, ScanRequest, ScanState
from app.security import SecretBox, redact
from app.services.connections import to_spec
from app.services.marks import apply_follow_ups, load_marks
from app.services.provider import current_settings, with_cost
from app.services.scans import purge_expired

log = get_logger("worker")
MAX_CLAIMS = 2  # A scan that kills its worker is retried once, then failed.


class DatabaseSink:
    def __init__(self, db: Database, scan_id: str, settings: Settings) -> None:
        self.db = db
        self.scan_id = scan_id
        self.settings = settings
        self._lock = asyncio.Lock()  # Keeps parallel agents from contending on SQLite.

    async def _write(self, fn: Any) -> None:
        def run() -> None:
            with self.db.session() as session:
                fn(session)

        async with self._lock:
            await asyncio.to_thread(run)

    async def event(self, stage: str, message: str, level: str = "info") -> None:
        await self._write(
            lambda s: s.add(
                ScanEvent(scan_id=self.scan_id, stage=stage, message=redact(message), level=level)
            )
        )

    async def task_started(self, kind: str, name: str) -> None:
        await self._write(
            lambda s: s.add(
                ScanTask(
                    scan_id=self.scan_id,
                    kind=kind,
                    name=name,
                    status=TaskStatus.RUNNING.value,
                    started_at=utcnow(),
                )
            )
        )

    async def task_finished(
        self,
        kind: str,
        name: str,
        status: TaskStatus,
        *,
        message: str = "",
        data: dict[str, Any] | None = None,
    ) -> None:
        def write(session: Any) -> None:
            row = session.scalar(
                select(ScanTask).where(
                    ScanTask.scan_id == self.scan_id, ScanTask.kind == kind, ScanTask.name == name
                )
            ) or ScanTask(scan_id=self.scan_id, kind=kind, name=name)
            row.status, row.message, row.data, row.finished_at = (
                status.value,
                redact(message),
                data or {},
                utcnow(),
            )
            session.add(row)
            if kind == "collect" and status == TaskStatus.SUCCEEDED and data:
                session.execute(
                    update(Connection)
                    .where(Connection.id == data["connection_id"])
                    .values(last_collected_at=utcnow())
                )

        await self._write(write)

    async def save_evidence(self, evidence: list[EvidenceItem]) -> None:
        def write(session: Any) -> None:
            session.add_all(
                Evidence(
                    scan_id=self.scan_id,
                    **{
                        **e.model_dump(mode="json", include={"nature", "data", "provenance"}),
                        **e.model_dump(exclude={"nature", "data", "provenance"}),
                    },
                )
                for e in evidence
            )

        await self._write(write)

    async def save_results(self, state: ScanState) -> None:
        report = state["report"]
        usage = with_cost(LLMUsage.model_validate(report["llm_usage"]), self.settings)
        report["llm_usage"] = usage.model_dump()
        partial = bool(state["issues"]) or any(o.status == TaskStatus.FAILED for o in state["outputs"])

        def write(session: Any) -> None:
            for finding, numbered in zip(state["findings"], report["findings"], strict=True):
                session.add(
                    FindingRow(
                        scan_id=self.scan_id,
                        number=numbered["id"],
                        fingerprint=finding.fingerprint,
                        details={
                            "facts": finding.facts,
                            "inferences": finding.inferences,
                            "limitations": finding.limitations,
                            "contributing_agents": [a.value for a in finding.contributing_agents],
                            "remediation": finding.remediation.model_dump() if finding.remediation else None,
                        },
                        agent=finding.agent.value,
                        category=finding.category.value,
                        priority=finding.priority.value,
                        **finding.model_dump(
                            include={
                                "issue",
                                "title",
                                "description",
                                "impact",
                                "confidence",
                                "resource",
                                "evidence_refs",
                                "recommended_action",
                                "observed_from",
                                "observed_to",
                            }
                        ),
                    )
                )
            for position, item in enumerate(report["recommendations"], 1):
                session.add(RecommendationRow(scan_id=self.scan_id, position=position, **item))
            session.add(Report(scan_id=self.scan_id, content=report))
            session.flush()
            scan = session.get(Scan, self.scan_id)
            apply_follow_ups(session, scan, state["request"].marks, state.get("follow_ups", []))
            scan.status = (ScanStatus.PARTIAL if partial else ScanStatus.COMPLETED).value
            scan.finished_at = utcnow()
            scan.health = report["health"]["status"]
            scan.finding_counts = dict(Counter(f.priority.value for f in state["findings"]))
            scan.usage = report["llm_usage"]
            scan.fixture_data = report["scan"]["fixture_data"]

        await self._write(write)


class ScanWorker:
    def __init__(
        self, settings: Settings, db: Database, supervisor_config: SupervisorConfig | None = None
    ) -> None:
        self.settings = settings
        self.db = db
        self.box = SecretBox.from_settings(settings)
        self.id = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:6]}"
        self.stop = asyncio.Event()
        self.supervisor_config = supervisor_config or SupervisorConfig(
            collect_timeout=settings.collect_timeout_seconds,
            agent_timeout=settings.agent_timeout_seconds,
            agent_concurrency=settings.agent_concurrency,
            max_attempts=settings.agent_max_attempts,
            max_evidence=settings.max_evidence_per_scan,
        )

    # --- Queue ---

    def claim(self) -> str | None:
        with self.db.session() as session:
            scan = session.scalar(
                select(Scan)
                .where(Scan.status == ScanStatus.QUEUED.value)
                .order_by(Scan.created_at)
                .limit(1)
                .with_for_update(skip_locked=True, of=Scan)
            )
            if scan is None:
                return None
            scan.status = ScanStatus.RUNNING.value
            scan.attempts += 1
            scan.started_at = scan.heartbeat_at = utcnow()
            return scan.id

    def recover_stale(self) -> None:
        """Requeue scans whose worker disappeared, and fail those that keep doing it."""
        cutoff = utcnow() - timedelta(seconds=self.settings.worker_stale_seconds)
        with self.db.session() as session:
            stale = session.scalars(
                select(Scan)
                .where(Scan.status == ScanStatus.RUNNING.value, Scan.heartbeat_at < cutoff)
                .with_for_update(skip_locked=True, of=Scan)
            ).all()
            for scan in stale:
                if scan.cancel_requested:
                    self._close(session, scan, ScanStatus.CANCELLED, "Scan cancelled.")
                elif scan.attempts >= MAX_CLAIMS:
                    self._close(
                        session, scan, ScanStatus.FAILED, "The worker stopped twice while running this scan."
                    )
                else:
                    self._requeue(session, scan, "The worker stopped. The scan will start again.")

    @staticmethod
    def _close(session: Any, scan: Scan, status: ScanStatus, message: str) -> None:
        scan.status, scan.finished_at = status.value, utcnow()
        if status == ScanStatus.FAILED:
            scan.error = message
        session.execute(
            update(ScanTask)
            .where(ScanTask.scan_id == scan.id, ScanTask.status == TaskStatus.RUNNING.value)
            .values(status=TaskStatus.CANCELLED.value, finished_at=utcnow())
        )
        level = "error" if status == ScanStatus.FAILED else "warning"
        session.add(ScanEvent(scan_id=scan.id, stage=status.value, level=level, message=message))

    @staticmethod
    def _requeue(session: Any, scan: Scan, message: str) -> None:
        for table in (ScanTask, Evidence):
            session.execute(delete(table).where(table.scan_id == scan.id))
        scan.status, scan.started_at, scan.heartbeat_at = ScanStatus.QUEUED.value, None, None
        session.add(ScanEvent(scan_id=scan.id, stage="queued", level="warning", message=message))

    def _finish(self, scan_id: str, status: ScanStatus, message: str) -> None:
        with self.db.session() as session:
            scan = session.get(Scan, scan_id)
            if scan and scan.status == ScanStatus.RUNNING.value:
                self._close(session, scan, status, message)

    # --- Execution ---

    def _load(self, scan_id: str) -> tuple[ScanRequest, Any]:
        with self.db.session() as session:
            scan = session.get_one(Scan, scan_id)
            params = scan.params
            connections = session.scalars(
                select(Connection).where(Connection.id.in_(params["connection_ids"]))
            ).all()
            blueprints = session.scalars(
                select(Blueprint).where(Blueprint.id.in_(params["blueprint_ids"]))
            ).all()
            choice = current_settings(session, self.settings)
            policy: AnalysisPolicy = self.settings.load_policy().merged(scan.environment.policy_overrides)
            request = ScanRequest(
                scan_id=scan.id,
                environment_id=scan.environment_id,
                environment_name=scan.environment.name,
                window_start=scan.window_start,
                window_end=scan.window_end,
                profile=WorkloadProfile(params["profile"]),
                connections=[to_spec(c, self.box) for c in connections],
                blueprints=[
                    BlueprintInput(id=b.id, filename=b.filename, content=b.content) for b in blueprints
                ],
                agents=[AgentName(a) for a in params["agents"]],
                policy=policy,
                share_level=choice.share_level,
                marks=load_marks(session, scan.environment_id),
            )
            return request, choice

    def _beat(self, scan_id: str) -> bool:
        """Record a heartbeat and report whether cancellation was requested."""
        with self.db.session() as session:
            session.execute(update(Scan).where(Scan.id == scan_id).values(heartbeat_at=utcnow()))
            return bool(session.scalar(select(Scan.cancel_requested).where(Scan.id == scan_id)))

    async def _watch(self, scan_id: str) -> None:
        """Returns when the user cancels the scan."""
        while not await asyncio.to_thread(self._beat, scan_id):  # noqa: ASYNC110 - polls the database
            await asyncio.sleep(self.settings.worker_poll_seconds)

    async def execute(self, scan_id: str) -> None:
        log.info("scan_started", scan_id=scan_id)
        provider = None
        tasks: list[asyncio.Task[Any]] = []
        try:
            request, choice = await asyncio.to_thread(self._load, scan_id)
            provider = build_provider(choice, self.settings)
            supervisor = Supervisor(
                DatabaseSink(self.db, scan_id, self.settings), provider, self.supervisor_config
            )
            work = asyncio.create_task(supervisor.run({"request": request}))
            watch = asyncio.create_task(self._watch(scan_id))
            tasks = [work, watch]
            done, _ = await asyncio.wait(
                tasks, timeout=self.settings.scan_timeout_seconds, return_when=asyncio.FIRST_COMPLETED
            )
            if work in done:
                state = work.result()
                if state.get("error"):
                    self._finish(scan_id, ScanStatus.FAILED, state["error"])
            elif watch in done:
                watch.result()  # Surfaces a database error instead of reporting a cancellation.
                await self._cancel(tasks)
                self._finish(scan_id, ScanStatus.CANCELLED, "Scan cancelled.")
            else:
                await self._cancel(tasks)
                self._finish(
                    scan_id,
                    ScanStatus.FAILED,
                    f"The scan took longer than {self.settings.scan_timeout_seconds:g} s.",
                )
        except asyncio.CancelledError:  # Shutdown: hand the scan back so another worker can run it.
            await self._cancel(tasks)
            with self.db.session() as session:
                scan = session.get(Scan, scan_id)
                if scan and scan.status == ScanStatus.RUNNING.value:
                    scan.attempts -= 1
                    self._requeue(session, scan, "The worker is restarting. The scan will start again.")
            raise
        except AppError as exc:
            self._finish(scan_id, ScanStatus.FAILED, exc.message)
        except Exception as exc:
            log.exception("scan_crashed", scan_id=scan_id)
            self._finish(
                scan_id, ScanStatus.FAILED, f"Unexpected {type(exc).__name__}. Details are in the worker log."
            )
        finally:
            await self._cancel(tasks)
            if provider is not None:
                await provider.aclose()
            log.info("scan_finished", scan_id=scan_id)

    @staticmethod
    async def _cancel(tasks: list[asyncio.Task[Any]]) -> None:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    # --- Loops ---

    async def _slot(self) -> None:
        while not self.stop.is_set():
            scan_id = None
            try:
                scan_id = await asyncio.to_thread(self.claim)
            except Exception:
                log.exception("claim_failed")
            if scan_id:
                await self.execute(scan_id)
            else:
                await self._pause(self.settings.worker_poll_seconds)

    async def _pause(self, seconds: float) -> None:
        try:
            async with asyncio.timeout(seconds):
                await self.stop.wait()
        except TimeoutError:
            pass

    def _maintain(self) -> None:
        with self.db.session() as session:
            worker = session.get(Worker, self.id) or Worker(id=self.id)
            worker.heartbeat_at = utcnow()
            session.add(worker)
            session.execute(delete(Worker).where(Worker.heartbeat_at < utcnow() - timedelta(hours=1)))
        self.recover_stale()
        with self.db.session() as session:
            if removed := purge_expired(session, self.settings.scan_retention_days):
                log.info("scans_purged", count=removed)

    async def _maintenance(self) -> None:
        while not self.stop.is_set():
            try:
                await asyncio.to_thread(self._maintain)
            except Exception:
                log.exception("maintenance_failed")
            await self._pause(10)

    async def run(self) -> None:
        log.info("worker_started", worker_id=self.id, concurrency=self.settings.worker_concurrency)
        slots = [asyncio.create_task(self._slot()) for _ in range(self.settings.worker_concurrency)]
        maintenance = asyncio.create_task(self._maintenance())
        await self.stop.wait()
        # Let running scans finish within the grace period, then hand them back.
        _, pending = await asyncio.wait(slots, timeout=self.settings.shutdown_grace_seconds)
        await self._cancel([*pending, maintenance])
        log.info("worker_stopped", worker_id=self.id)


async def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    db = Database(settings.database_url)
    if problem := db.pending_migration():
        raise SystemExit(problem)
    worker = ScanWorker(settings, db)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, worker.stop.set)
        except NotImplementedError:  # Windows event loops
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(worker.stop.set))
    await worker.run()
    db.dispose()


if __name__ == "__main__":
    asyncio.run(main())
