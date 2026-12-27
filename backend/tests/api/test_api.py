import asyncio
import json
from datetime import timedelta

import pytest
from conftest import BLUEPRINTS, wait_until
from sqlalchemy import inspect, select

from app.database.tables import Base, Connection, Scan, ScanTask, utcnow
from app.llm.mock import MockProvider
from app.models.domain import ScanStatus
from app.orchestration.graph import SupervisorConfig
from app.services.scans import purge_expired
from app.worker import ScanWorker

SECRET = "very-secret-token-value"


@pytest.fixture
def environment(client) -> str:
    return client.post("/api/v1/environments", json={"name": "Demo"}).json()["id"]


def add_connection(client, environment, kind="prometheus", secrets=None, **config):
    return client.post(
        "/api/v1/connections",
        json={
            "environment_id": environment,
            "name": kind,
            "kind": kind,
            "config": config,
            "secrets": secrets or {},
        },
    )


def upload(client, name="kubernetes-inference-platform.yaml", content=None):
    return client.post(
        "/api/v1/blueprints", files={"file": (name, content or (BLUEPRINTS / name).read_bytes())}
    )


@pytest.fixture
def worker(settings, db) -> ScanWorker:
    return ScanWorker(settings, db, SupervisorConfig(retry_delay=0.01))


def run_next(worker: ScanWorker) -> str | None:
    scan_id = worker.claim()
    if scan_id:
        asyncio.run(worker.execute(scan_id))
    return scan_id


def connect_all(client, environment, server) -> None:
    for kind, config in {
        "prometheus": {},
        "grafana": {},
        "elasticsearch": {"index": "app-logs-*"},
        "splunk": {"index": "app_logs"},
    }.items():
        assert add_connection(client, environment, kind, url=server.url, **config).status_code == 201
    response = add_connection(client, environment, "kubernetes", api_server=server.url, namespaces=["demo"])
    assert response.status_code == 201


# --- Database ---


def test_migrations_match_models_and_reverse(db) -> None:
    from alembic import command
    from alembic.autogenerate import compare_metadata
    from alembic.runtime.migration import MigrationContext

    assert db.pending_migration() is None
    with db.engine.connect() as connection:
        context = MigrationContext.configure(connection, opts={"compare_type": False})
        assert compare_metadata(context, Base.metadata) == []
    command.downgrade(db.alembic_config(), "base")
    assert "Run the migrate command" in db.pending_migration()
    assert set(inspect(db.engine).get_table_names()) <= {"alembic_version"}
    command.upgrade(db.alembic_config(), "head")


# --- Basics ---


def test_health_and_readiness(client) -> None:
    assert client.get("/health").json() == {"status": "ok"}
    body = client.get("/ready").json()
    assert body["status"] == "ready" and "no active worker" in body["checks"]["worker"]


def test_errors_share_one_shape(client) -> None:
    for response, status, code in (
        (client.get("/api/v1/scans/nope"), 404, "not_found"),
        (client.get("/nope"), 404, "not_found"),
        (client.post("/api/v1/environments", json={}), 422, "validation_failed"),
        (client.delete("/health"), 405, "method_not_allowed"),
    ):
        error = response.json()["error"]
        assert (response.status_code, error["code"]) == (status, code)
        assert error["message"] and error["request_id"] == response.headers["x-request-id"]


def test_validation_errors_do_not_echo_input(client, environment) -> None:
    response = client.post(
        "/api/v1/connections",
        json={
            "environment_id": environment,
            "name": "x",
            "kind": "prometheus",
            "config": {},
            "secrets": {"bearer_token": [SECRET]},
        },
    )
    assert response.status_code == 422 and SECRET not in response.text


def test_unknown_host_is_refused(client) -> None:
    assert client.get("/health", headers={"Host": "attacker.example"}).status_code == 400


def test_large_requests_are_refused(client) -> None:
    response = client.post("/api/v1/environments", content=b"x" * 5_000_001)
    assert response.status_code == 413 and response.json()["error"]["code"] == "request_too_large"

    def chunks():  # No Content-Length, so the limit has to be enforced while reading.
        for _ in range(6):
            yield b"x" * 1_000_000

    assert client.post("/api/v1/environments", content=chunks()).status_code == 413


def test_openapi_is_generated(client) -> None:
    paths = client.get("/openapi.json").json()["paths"]
    assert "/api/v1/scans/compare" in paths and len(paths) >= 20


# --- Environments and connections ---


def test_environment_policy_is_validated(client, environment) -> None:
    bad = client.post(
        "/api/v1/environments",
        json={"name": "B", "policy_overrides": {"error_ratio": {"medium": 2, "high": 1}}},
    )
    assert bad.status_code == 422
    assert client.post("/api/v1/environments", json={"name": "Demo"}).status_code == 409


def test_secrets_are_masked_and_encrypted(client, environment, db, fixture_server) -> None:
    created = add_connection(client, environment, secrets={"bearer_token": SECRET}, url=fixture_server.url)
    assert created.json()["secrets"] == {"bearer_token": "********"}
    listing = client.get("/api/v1/connections")
    assert SECRET not in created.text + listing.text
    with db.session() as session:
        stored = session.scalars(select(Connection)).one().secrets_encrypted
        assert stored and SECRET not in stored


def test_changing_the_address_requires_the_secret_again(client, environment, fixture_server) -> None:
    connection = add_connection(
        client, environment, secrets={"bearer_token": SECRET}, url=fixture_server.url
    ).json()
    path = f"/api/v1/connections/{connection['id']}"
    moved = client.patch(path, json={"config": {"url": "http://evil.example"}})
    assert (moved.status_code, moved.json()["error"]["code"]) == (422, "credentials_required")
    masked = client.patch(
        path, json={"config": {"url": "http://evil.example"}, "secrets": {"bearer_token": "********"}}
    )
    assert masked.status_code == 422
    tuned = client.patch(path, json={"config": {"url": fixture_server.url, "timeout_seconds": 5}})
    assert tuned.status_code == 200 and tuned.json()["secrets"]
    assert client.patch(path, json={"secrets": {"bearer_token": ""}}).json()["secrets"] == {}


def test_connection_test_is_recorded(client, environment, fixture_server) -> None:
    connection = add_connection(client, environment, url=fixture_server.url).json()
    path = f"/api/v1/connections/{connection['id']}"
    assert client.post(f"{path}/test").json()["ok"] is True
    client.patch(path, json={"config": {"url": "http://127.0.0.1:9", "timeout_seconds": 1}})
    result = client.post(f"{path}/test").json()
    assert result["ok"] is False
    assert any(text in result["message"] for text in ("Could not reach", "did not respond"))
    listed = client.get("/api/v1/connections").json()[0]
    assert listed["last_test_ok"] is False and listed["last_test_at"]
    assert client.delete(path).status_code == 204


def test_invalid_connection_is_refused(client, environment) -> None:
    response = add_connection(client, environment, url="not-a-url")
    assert response.status_code == 422 and "http" in response.json()["error"]["message"]


# --- Blueprints ---


def test_blueprint_upload(client) -> None:
    first = upload(client)
    assert first.status_code == 201
    assert first.json()["summary"]["workloads"] == ["chat-gateway", "inference-engine", "vector-store"]
    assert upload(client).json()["id"] == first.json()["id"]  # The same file is stored once.
    assert upload(client, "x.sh", b"echo").json()["error"]["code"] == "unsupported_file_type"
    assert upload(client, "x.yaml", b"\xff\xfe\x00").status_code == 422
    assert upload(client, "x.yaml", b"a" * 1_000_001).status_code == 422
    assert client.delete(f"/api/v1/blueprints/{first.json()['id']}").status_code == 204


# --- Scans ---


def test_scan_validation(client, environment) -> None:
    def create(**body):
        return client.post("/api/v1/scans", json={"environment_id": environment, **body})

    assert "at least one" in create().json()["error"]["message"]
    assert create(connection_ids=["x"]).status_code == 422
    assert create(blueprint_ids=["x"]).status_code == 422
    assert create(time_range_minutes=100_000).status_code == 422
    assert create(agents=[]).status_code == 422
    assert create(window_end="2026-01-01T00:00:00").status_code == 422


def test_full_scan_flow_and_comparison(client, environment, fixture_server, worker) -> None:
    connect_all(client, environment, fixture_server)
    blueprint = upload(client).json()["id"]
    body = {"environment_id": environment, "blueprint_ids": [blueprint], "time_range_minutes": 15}

    created = client.post("/api/v1/scans", json=body)
    assert created.status_code == 202 and created.json()["status"] == "queued"
    duplicate = client.post("/api/v1/scans", json=body)
    assert (duplicate.status_code, duplicate.json()["error"]["code"]) == (409, "scan_in_progress")
    base = run_next(worker)

    fixture_server.scenario = "degraded"
    client.post("/api/v1/scans", json=body)
    target = run_next(worker)

    scan = client.get(f"/api/v1/scans/{target}").json()
    assert scan["status"] == "completed", scan["error"]
    assert scan["has_report"] and scan["fixture_data"] and scan["health"] == "degraded"
    assert {t["kind"] for t in scan["tasks"]} == {"collect", "agent", "report"}
    assert all(t["status"] == "succeeded" and t["finished_at"] for t in scan["tasks"])
    assert all(c["last_collected_at"] for c in client.get("/api/v1/connections").json())

    findings = client.get("/api/v1/findings", params={"scan_id": target}).json()
    assert findings["total"] == sum(scan["finding_counts"].values()) == len(findings["items"])
    ranks = [
        ["critical", "high", "medium", "low", "informational"].index(f["priority"]) for f in findings["items"]
    ]
    assert ranks == sorted(ranks)
    first = findings["items"][0]
    evidence = client.get(f"/api/v1/scans/{target}/evidence", params={"ref": first["evidence_refs"]}).json()
    assert {e["ref"] for e in evidence["items"]} == set(first["evidence_refs"])

    for params, check in (
        ({"category": "capacity"}, lambda f: f["category"] == "capacity"),
        ({"priority": "high"}, lambda f: f["priority"] == "high"),
        ({"resource": "GATEWAY"}, lambda f: "gateway" in f["resource"]),
        ({"min_confidence": 0.9}, lambda f: f["confidence"] >= 0.9),
        ({"environment_id": environment, "scan_id": base}, lambda f: f["scan_id"] == base),
    ):
        items = client.get("/api/v1/findings", params=params).json()["items"]
        assert items and all(check(f) for f in items), params
    assert client.get("/api/v1/findings", params={"resource": "%"}).json()["total"] == 0

    patched = client.patch(f"/api/v1/findings/{first['id']}", json={"status": "not_needed"})
    assert patched.json()["status"] == "not_needed"
    assert first["remediation"]["steps"] and first["remediation"]["verify"]

    nodes = client.get(f"/api/v1/scans/{target}/nodes").json()
    assert nodes["available"] and [n["name"] for n in nodes["nodes"]] == ["demo-node-1", "demo-node-2"]
    busy = nodes["nodes"][0]
    assert {m["metric"] for m in busy["metrics"]} >= {"node_cpu_utilization", "node_memory_utilization"}
    assert all(nodes["points"][m["ref"]] for n in nodes["nodes"] for m in n["metrics"])
    assert nodes["points"][busy["workloads"][0]["cpu"]["ref"]]
    # The findings of the nodes themselves, and those of the workloads that run on them.
    own = {i for n in nodes["nodes"] for i in n["findings"]}
    placed = {w["name"] for n in nodes["nodes"] for w in n["workloads"]}
    listed = {f["number"]: f["component"] for f in nodes["findings"]}
    assert own <= set(listed) and set(listed) > own
    assert all(component in placed for number, component in listed.items() if number not in own)

    report = client.get(f"/api/v1/scans/{target}/report")
    assert report.json()["findings"]
    markdown = client.get(f"/api/v1/scans/{target}/report", params={"format": "markdown", "download": True})
    assert (
        markdown.text.startswith("# Infrastructure report")
        and "attachment" in markdown.headers["content-disposition"]
    )

    graph = client.get(f"/api/v1/scans/{target}/map").json()
    basis = {(e["source"], e["target"]): e["basis"] for e in graph["edges"] if e["kind"] == "depends_on"}
    assert basis["chat-gateway", "inference-engine"] == ["declared", "observed"]
    assert basis["chat-gateway", "vector-store"] == ["declared"]

    overview = client.get("/api/v1/overview").json()
    assert (
        overview["latest"]["scan"]["id"] == target
        and overview["latest"]["kpis"]
        and overview["latest"]["trends"]
    )
    assert overview["latest"]["active_findings"] == findings["total"] - 1

    comparison = client.get("/api/v1/scans/compare", params={"base": base, "target": target}).json()
    assert "latency_above_objective:chat-gateway" in {f["fingerprint"] for f in comparison["new"]}
    assert "single_instance:vector-store" in {f["fingerprint"] for f in comparison["persistent"]}
    assert comparison["windows_comparable"] and any("overlap" in n for n in comparison["notes"])
    p95 = next(
        m
        for m in comparison["metrics"]["latency"]
        if m["metric"] == "latency_p95" and m["component"] == "chat-gateway"
    )
    assert p95["after"] > p95["before"]
    back = client.get("/api/v1/scans/compare", params={"base": target, "target": base}).json()
    assert "latency_above_objective:chat-gateway" in {f["fingerprint"] for f in back["resolved"]}
    assert any("Swap them" in n for n in back["notes"])


def test_marks_are_checked_by_the_next_scan(client, environment, fixture_server, worker, db) -> None:
    connect_all(client, environment, fixture_server)
    key = "latency_above_objective:chat-gateway"

    def scan(scenario: str) -> tuple[dict, dict, dict]:
        fixture_server.scenario = scenario
        client.post("/api/v1/scans", json={"environment_id": environment})
        scan_id = run_next(worker)
        items = client.get("/api/v1/findings", params={"scan_id": scan_id}).json()["items"]
        report = client.get(f"/api/v1/scans/{scan_id}/report").json()
        follow_up = {f["fingerprint"]: f for f in report["follow_up"]}
        return {f["fingerprint"]: f for f in items}, follow_up, client.get(f"/api/v1/scans/{scan_id}").json()

    def status(finding: dict) -> str:
        items = client.get("/api/v1/findings", params={"scan_id": finding["scan_id"]}).json()["items"]
        return next(f["status"] for f in items if f["id"] == finding["id"])

    first, follow_up, _ = scan("degraded")
    assert follow_up == {} and first[key]["mark"] is None
    before = client.get("/api/v1/overview").json()["latest"]["active_findings"]
    marked = client.patch(
        f"/api/v1/findings/{first[key]['id']}",
        json={"status": "corrected", "note": "Raised the limit, password=hunter2"},
    ).json()
    assert marked["status"] == "corrected" and "outcome" not in marked["mark"]
    assert marked["mark"]["note"].startswith("Raised the limit") and "hunter2" not in marked["mark"]["note"]
    other = first["error_ratio_high:chat-gateway"]
    client.patch(f"/api/v1/findings/{other['id']}", json={"status": "not_needed"})
    latest = client.get("/api/v1/overview").json()["latest"]
    assert (latest["active_findings"], latest["awaiting_check"], latest["not_needed"]) == (before - 2, 1, 1)

    # Not fixed: the scan says so, opens it again and keeps the choice about the other finding.
    second, follow_up, detail = scan("degraded")
    assert follow_up[key]["outcome"] == "still_present" and follow_up[key]["finding"] == second[key]["number"]
    assert second[key]["status"] == "reopened" == status(first[key])
    assert "found it again" in second[key]["mark"]["message"]
    assert second[other["fingerprint"]]["status"] == "not_needed"
    assert any(e["stage"] == "follow_up" and e["level"] == "warning" for e in detail["events"])
    latest = client.get("/api/v1/overview").json()["latest"]
    assert [f["id"] for f in latest["still_present"]] == [second[key]["id"]]
    markdown = client.get(f"/api/v1/scans/{detail['id']}/report", params={"format": "markdown"}).text
    assert "## Follow-up on marked findings" in markdown and "**Still present**" in markdown

    # Fixed: confirmed on the findings that were marked.
    client.patch(f"/api/v1/findings/{second[key]['id']}", json={"status": "corrected"})
    third, follow_up, _ = scan("baseline")
    assert key not in third and follow_up[key]["outcome"] == "confirmed" and follow_up[key]["finding"] is None
    assert status(second[key]) == "confirmed"

    # Back again: reported although it had been confirmed.
    fourth, follow_up, _ = scan("degraded")
    assert follow_up[key]["outcome"] == "returned" and fourth[key]["status"] == "reopened"
    client.patch(f"/api/v1/findings/{fourth[key]['id']}", json={"status": "open"})
    fifth, follow_up, _ = scan("degraded")
    assert key not in follow_up and fifth[key]["status"] == "open" and fifth[key]["mark"] is None


def test_mark_made_during_a_scan_waits_for_the_next_one(
    client, environment, fixture_server, worker, db
) -> None:
    from app.database.tables import FindingMarkRow, FindingRow
    from app.services.marks import apply_follow_ups, load_marks

    connect_all(client, environment, fixture_server)
    fixture_server.scenario = "degraded"
    ids = []
    for _ in range(2):
        client.post("/api/v1/scans", json={"environment_id": environment})
        ids.append(run_next(worker))
    old, new = (client.get("/api/v1/findings", params={"scan_id": i}).json()["items"][0] for i in ids)
    with db.session() as session:
        loaded = load_marks(session, environment)
    client.patch(f"/api/v1/findings/{old['id']}", json={"status": "corrected"})
    with db.session() as session:
        session.get(FindingRow, new["id"]).status = "open"
        session.flush()
        apply_follow_ups(session, session.get(Scan, ids[1]), loaded, [])
    with db.session() as session:
        assert session.get(FindingRow, new["id"]).status == "corrected"
        assert session.scalar(select(FindingMarkRow)).state == "corrected"


def test_only_users_choices_can_be_set(client, environment, fixture_server, worker) -> None:
    fixture_server.scenario = "degraded"
    add_connection(client, environment, url=fixture_server.url)
    client.post("/api/v1/scans", json={"environment_id": environment})
    run_next(worker)
    path = f"/api/v1/findings/{client.get('/api/v1/findings').json()['items'][0]['id']}"
    for body in ({"status": "confirmed"}, {"status": "reopened"}, {"status": "corrected", "note": "x" * 501}):
        assert client.patch(path, json=body).status_code == 422
    assert client.patch(path, json={"status": "acknowledged"}).json()["status"] == "acknowledged"


def test_scan_from_an_older_version_has_no_node_statistics(
    client, environment, fixture_server, worker, db
) -> None:
    from app.database.tables import FindingRow, Report

    fixture_server.scenario = "degraded"
    add_connection(client, environment, url=fixture_server.url)
    client.post("/api/v1/scans", json={"environment_id": environment})
    scan_id = run_next(worker)
    with db.session() as session:
        report = session.get(Report, scan_id)
        content = {k: v for k, v in report.content.items() if k not in ("nodes", "follow_up")}
        content["findings"] = [
            {k: v for k, v in f.items() if k != "remediation"} for f in content["findings"]
        ]
        report.content = content
        for row in session.scalars(select(FindingRow)):
            row.details = {k: v for k, v in row.details.items() if k != "remediation"}
    assert client.get(f"/api/v1/scans/{scan_id}/nodes").json()["available"] is False
    assert client.get("/api/v1/findings").json()["items"][0]["remediation"] is None
    assert client.get("/api/v1/overview").json()["latest"]["nodes"] == []
    assert client.get(f"/api/v1/scans/{scan_id}/report", params={"format": "markdown"}).status_code == 200


def test_comparison_does_not_call_unchecked_findings_resolved(
    client, environment, fixture_server, worker
) -> None:
    fixture_server.scenario = "degraded"
    prometheus = add_connection(client, environment, url=fixture_server.url).json()["id"]
    logs = add_connection(
        client, environment, "elasticsearch", url=fixture_server.url, index="app-logs-*"
    ).json()["id"]
    client.post("/api/v1/scans", json={"environment_id": environment, "connection_ids": [prometheus, logs]})
    base = run_next(worker)
    client.post(
        "/api/v1/scans",
        json={"environment_id": environment, "connection_ids": [prometheus], "time_range_minutes": 60},
    )
    target = run_next(worker)
    result = client.get("/api/v1/scans/compare", params={"base": base, "target": target}).json()
    assert {f["fingerprint"].split(":")[0] for f in result["not_rechecked"]} >= {"log_timeout"}
    assert not [f for f in result["resolved"] if f["fingerprint"].startswith("log_")]
    assert result["windows_comparable"] is False and "indicative only" in " ".join(result["notes"])


def test_comparison_errors(client, environment) -> None:
    get = lambda **p: client.get("/api/v1/scans/compare", params=p)  # noqa: E731
    assert get(base="a", target="a").status_code == 422
    assert get(base="a", target="b").status_code == 404


def test_partial_scan_when_a_source_is_down(client, environment, fixture_server, worker) -> None:
    add_connection(client, environment, url=fixture_server.url)
    add_connection(client, environment, "grafana", url="http://127.0.0.1:9", timeout_seconds=1)
    client.post("/api/v1/scans", json={"environment_id": environment})
    scan = client.get(f"/api/v1/scans/{run_next(worker)}").json()
    assert scan["status"] == "partial" and scan["has_report"]


def test_failed_scan_reports_the_reason(client, environment, fixture_server, worker) -> None:
    add_connection(client, environment, url="http://127.0.0.1:9", timeout_seconds=1)
    client.post("/api/v1/scans", json={"environment_id": environment})
    scan_id = run_next(worker)
    scan = client.get(f"/api/v1/scans/{scan_id}").json()
    assert scan["status"] == "failed" and "No evidence" in scan["error"]
    assert client.get(f"/api/v1/scans/{scan_id}/report").json()["error"]["code"] == "report_missing"


def queue_blueprint_scan(client, environment) -> str:
    blueprint = upload(client).json()["id"]
    return client.post(
        "/api/v1/scans", json={"environment_id": environment, "blueprint_ids": [blueprint]}
    ).json()["id"]


def test_cancel_queued_scan(client, environment, worker) -> None:
    scan_id = queue_blueprint_scan(client, environment)
    assert client.post(f"/api/v1/scans/{scan_id}/cancel").json()["status"] == "cancelled"
    assert worker.claim() is None
    assert client.post(f"/api/v1/scans/{scan_id}/cancel").status_code == 409


class SlowProvider(MockProvider):
    async def generate(self, task, schema):
        await asyncio.sleep(30)


def test_cancel_running_scan(client, environment, worker, monkeypatch) -> None:
    import threading

    monkeypatch.setattr("app.worker.build_provider", lambda *_: SlowProvider())
    scan_id = queue_blueprint_scan(client, environment)
    thread = threading.Thread(target=run_next, args=(worker,))
    thread.start()
    wait_until(
        lambda: any(t["status"] == "running" for t in client.get(f"/api/v1/scans/{scan_id}").json()["tasks"])
    )
    client.post(f"/api/v1/scans/{scan_id}/cancel")
    thread.join(10)
    scan = client.get(f"/api/v1/scans/{scan_id}").json()
    assert scan["status"] == "cancelled" and not [t for t in scan["tasks"] if t["status"] == "running"]


def test_shutdown_hands_the_scan_back(client, environment, worker, monkeypatch, db) -> None:
    monkeypatch.setattr("app.worker.build_provider", lambda *_: SlowProvider())
    scan_id = queue_blueprint_scan(client, environment)
    worker.settings.shutdown_grace_seconds = 0.05

    async def scenario() -> None:
        task = asyncio.create_task(worker.run())
        while client.get(f"/api/v1/scans/{scan_id}").json()["status"] != "running":
            await asyncio.sleep(0.02)
        await asyncio.sleep(0.1)
        worker.stop.set()
        await asyncio.wait_for(task, 10)

    asyncio.run(scenario())
    with db.session() as session:
        scan = session.get(Scan, scan_id)
        assert (scan.status, scan.attempts) == ("queued", 0)


def test_stale_scans_are_retried_once_then_failed(client, environment, worker, db) -> None:
    scan_id = queue_blueprint_scan(client, environment)
    for expected in ("queued", "failed"):
        assert worker.claim() == scan_id
        with db.session() as session:
            session.get(Scan, scan_id).heartbeat_at = utcnow() - timedelta(hours=1)
            session.add(ScanTask(scan_id=scan_id, kind="agent", name="metrics", status="running"))
        worker.recover_stale()
        assert client.get(f"/api/v1/scans/{scan_id}").json()["status"] == expected


def test_event_stream_replays_and_ends(client, environment, worker) -> None:
    scan_id = queue_blueprint_scan(client, environment)
    run_next(worker)
    text = client.get(f"/api/v1/scans/{scan_id}/events").text
    assert "The report is ready." in text and text.rstrip().endswith('data: {"status": "completed"}')
    last = [line for line in text.splitlines() if line.startswith("id: ")][-1][4:]
    resumed = client.get(f"/api/v1/scans/{scan_id}/events", headers={"Last-Event-ID": last}).text
    assert "event: progress" not in resumed


def test_retention_removes_only_expired_scans(client, environment, worker, db) -> None:
    old = queue_blueprint_scan(client, environment)
    run_next(worker)
    recent = queue_blueprint_scan(client, environment)
    run_next(worker)
    with db.session() as session:
        session.get(Scan, old).finished_at = utcnow() - timedelta(days=40)
    with db.session() as session:
        assert purge_expired(session, 0) == 0
        assert purge_expired(session, 30) == 1
    assert client.get(f"/api/v1/scans/{old}").status_code == 404
    assert client.get(f"/api/v1/scans/{recent}").status_code == 200


def test_scan_list_filters_and_sorts(client, environment, worker) -> None:
    done = queue_blueprint_scan(client, environment)
    run_next(worker)
    queued = queue_blueprint_scan(client, environment)
    listing = client.get("/api/v1/scans", params={"sort": "created_at", "order": "asc"}).json()
    assert [s["id"] for s in listing["items"]] == [done, queued] and listing["total"] == 2
    assert client.get("/api/v1/scans", params={"status": ScanStatus.QUEUED.value}).json()["total"] == 1


def test_scan_list_sorts_by_duration(client, environment, worker, db) -> None:
    durations = {}
    for seconds in (30, 5, 90):
        scan_id = queue_blueprint_scan(client, environment)
        run_next(worker)
        durations[seconds] = scan_id
        with db.session() as session:
            scan = session.get(Scan, scan_id)
            scan.finished_at = scan.started_at + timedelta(seconds=seconds)
    waiting = queue_blueprint_scan(client, environment)
    for order, expected in (("asc", [5, 30, 90]), ("desc", [90, 30, 5])):
        items = client.get("/api/v1/scans", params={"sort": "duration", "order": order}).json()["items"]
        assert [s["id"] for s in items] == [*(durations[s] for s in expected), waiting]


# --- Provider ---


def test_provider_settings(client) -> None:
    status = client.get("/api/v1/provider").json()
    assert status["active"]["provider"] == "mock"
    refused = client.put("/api/v1/provider", json={"provider": "openai", "model": "m"})
    assert refused.status_code == 422 and "OPENAI_API_KEY" in refused.json()["error"]["message"]
    assert (
        client.put("/api/v1/provider", json={"provider": "openai", "endpoint": "http://evil"}).status_code
        == 422
    )
    saved = client.put("/api/v1/provider", json={"provider": "ollama", "model": "qwen3:8b"}).json()
    assert saved["active"]["resolved_model"] == "qwen3:8b"
    assert client.post("/api/v1/provider/test", json={"provider": "mock"}).json()["ok"] is True


def test_logs_do_not_contain_secrets(client, environment, fixture_server, capsys) -> None:
    from app.logging import configure_logging, get_logger

    configure_logging("DEBUG", True)
    get_logger("t").info("call", header=f"Authorization: Bearer {SECRET}", nested={"x": f"token={SECRET}"})
    connection = add_connection(
        client, environment, secrets={"bearer_token": SECRET}, url=fixture_server.url
    ).json()
    client.post(f"/api/v1/connections/{connection['id']}/test")
    captured = capsys.readouterr()
    assert SECRET not in captured.out + captured.err
    assert json.loads(captured.out.splitlines()[0])["event"] == "call"
