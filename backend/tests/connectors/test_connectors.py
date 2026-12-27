import json
from datetime import UTC, datetime, timedelta

import pytest
from conftest import make_spec

from app.connectors.base import ConnectionSpec, ConnectorError
from app.connectors.kubernetes import KubernetesConnector, load_kubeconfig
from app.connectors.logs import LogRecord, classify, normalize_level, parse_timestamp
from app.connectors.metric_catalog import CATALOG
from app.connectors.prometheus import PrometheusConnector
from app.connectors.registry import CONNECTORS, build_connector
from app.models.domain import ConnectionKind, SourceKind


async def collect(kind, server, scope, secrets=None, **config):
    connector = build_connector(make_spec(kind, server, secrets, **config))
    try:
        return await connector.collect(scope)
    finally:
        await connector.aclose()


@pytest.mark.parametrize("kind", list(ConnectionKind))
async def test_connection_test_succeeds(kind, fixture_server) -> None:
    connector = build_connector(make_spec(kind, fixture_server))
    result = await connector.test_connection()
    await connector.aclose()
    assert result.ok and result.latency_ms is not None
    assert result.details["fixture"] is True


@pytest.mark.parametrize("kind", list(ConnectionKind))
async def test_evidence_has_provenance(kind, fixture_server, scope) -> None:
    fixture_server.scenario = "degraded"
    result = await collect(kind, fixture_server, scope)
    assert result.evidence
    for item in result.evidence:
        assert item.provenance.source == SourceKind(kind.value)
        assert item.provenance.connection_id and item.provenance.query
        assert item.provenance.fixture is True
        assert item.observed_at.tzinfo is not None


@pytest.mark.parametrize("kind", list(ConnectionKind))
async def test_unreachable_server_is_a_clear_retryable_error(kind, fixture_server, scope) -> None:
    spec = make_spec(kind, fixture_server, timeout_seconds=1)
    key = "api_server" if kind == ConnectionKind.KUBERNETES else "url"
    spec.config[key] = "http://127.0.0.1:9"
    connector = build_connector(spec)
    with pytest.raises(ConnectorError) as caught:
        await connector.collect(scope)
    await connector.aclose()
    assert caught.value.code in ("unreachable", "timeout") and caught.value.retryable


@pytest.mark.parametrize("kind", list(ConnectionKind))
async def test_slow_server_times_out(kind, fixture_server, scope) -> None:
    fixture_server.delay = 1.0
    with pytest.raises(ConnectorError) as caught:
        await collect(kind, fixture_server, scope, timeout_seconds=0.2)
    assert caught.value.retryable


@pytest.mark.parametrize(
    ("kind", "field"),
    [
        (ConnectionKind.PROMETHEUS, "bearer_token"),
        (ConnectionKind.GRAFANA, "api_token"),
        (ConnectionKind.SPLUNK, "token"),
        (ConnectionKind.KUBERNETES, "token"),
    ],
)
async def test_credentials_are_sent_and_never_echoed(kind, field, fixture_server, scope) -> None:
    fixture_server.token = "right-token"
    assert (await collect(kind, fixture_server, scope, {field: "right-token"})).evidence
    with pytest.raises(ConnectorError) as caught:
        await collect(kind, fixture_server, scope, {field: "wrong-token"})
    assert caught.value.code == "unauthorized"
    assert "wrong-token" not in caught.value.message
    assert "wrong-token" not in repr(make_spec(kind, fixture_server, {field: "wrong-token"}))


@pytest.mark.parametrize(
    ("kind", "config", "message"),
    [
        (ConnectionKind.PROMETHEUS, {"url": "ftp://x"}, "http"),
        (ConnectionKind.PROMETHEUS, {"url": "http://u:p@x"}, "credentials"),
        (
            ConnectionKind.PROMETHEUS,
            {"url": "http://x", "scope_selector": 'a="b"} or vector(1'},
            "label matchers",
        ),
        (ConnectionKind.PROMETHEUS, {"url": "http://x", "metric_mappings": {"nope": "up"}}, "unknown metric"),
        (ConnectionKind.PROMETHEUS, {"url": "http://x", "surprise": 1}, "surprise"),
        (ConnectionKind.ELASTICSEARCH, {"url": "http://x", "index": "*"}, "specific"),
        (ConnectionKind.ELASTICSEARCH, {"url": "http://x", "index": "a/_delete"}, "specific"),
        (ConnectionKind.SPLUNK, {"url": "http://x", "index": 'main" | delete'}, "single index"),
        (ConnectionKind.KUBERNETES, {"api_server": "https://x", "namespaces": []}, "namespaces"),
        (
            ConnectionKind.KUBERNETES,
            {"api_server": "https://x", "namespaces": ["../kube-system"]},
            "valid namespace",
        ),
        (ConnectionKind.KUBERNETES, {"namespaces": ["demo"]}, "api_server"),
    ],
)
def test_invalid_configuration(kind, config, message) -> None:
    with pytest.raises(ConnectorError, match=message) as caught:
        CONNECTORS[kind].validate_config(config, {})
    assert caught.value.code == "invalid_config"


def test_unknown_credential_field_is_refused() -> None:
    with pytest.raises(ConnectorError, match="Unknown credential"):
        CONNECTORS[ConnectionKind.PROMETHEUS].validate_config({"url": "http://x"}, {"passwrod": "x"})


# --- Prometheus ---


async def test_prometheus_series_and_missing_metrics(fixture_server, scope) -> None:
    result = await collect(ConnectionKind.PROMETHEUS, fixture_server, scope)
    metrics = {e.metric for e in result.evidence}
    assert {"latency_p95", "error_ratio", "cpu_saturation", "ttft_p95", "node_cpu_utilization"} <= metrics
    assert "consumer_lag" in result.missing_metrics
    cpu = next(
        e for e in result.evidence if e.metric == "cpu_saturation" and e.component == "inference-engine"
    )
    assert "process_cpu_seconds_total" in cpu.provenance.query  # The fallback query was used and recorded.
    assert cpu.data["stats"]["samples"] == 61
    assert cpu.data["stats"]["recent_avg"] == pytest.approx(0.457, abs=0.02)


async def test_prometheus_partial_failure_keeps_other_metrics(fixture_server, scope) -> None:
    connector = PrometheusConnector(make_spec(ConnectionKind.PROMETHEUS, fixture_server))
    original = connector.range_query

    async def flaky(query, *args):
        if "app_queue_depth" in query:
            raise ConnectorError("query_failed", "bad query")
        return await original(query, *args)

    connector.range_query = flaky
    result = await connector.collect(scope)
    await connector.aclose()
    assert [i.message for i in result.issues] == ["Queue depth: bad query"]
    assert any(e.metric == "latency_p95" for e in result.evidence)


async def test_services_with_different_metric_names_are_measured_side_by_side(fixture_server, scope) -> None:
    connector = PrometheusConnector(make_spec(ConnectionKind.PROMETHEUS, fixture_server))
    ends = [[scope.start.timestamp(), "1"], [scope.end.timestamp(), "1"]]
    answers = {
        "app_queue_depth": [{"metric": {"service": "simulator"}, "values": ends}],
        "vllm:": [{"metric": {"service": "simulator"}, "values": [[scope.end.timestamp(), "99"]]}],
        "llamacpp:": [{"metric": {"service": "llm-server"}, "values": ends}],
    }

    async def answer(query, *_):
        return next(a for name, a in answers.items() if name in query)

    connector.range_query = answer
    by_key = {m.key: m for m in CATALOG}
    items = await connector._collect_metric(by_key["queue_depth"], scope, 15, "60s")
    assert {i.component: i.value for i in items} == {"simulator": 1, "llm-server": 1}
    assert "llamacpp" in next(i for i in items if i.component == "llm-server").provenance.query

    async def later_failure(query, *_):
        if "vllm:" in query:
            raise ConnectorError("query_failed", "bad query")
        return answers["app_queue_depth"]

    connector.range_query = later_failure
    assert len(await connector._collect_metric(by_key["queue_depth"], scope, 15, "60s")) == 1
    await connector.aclose()


async def test_nodes_use_one_expression_for_all(fixture_server, scope) -> None:
    connector = PrometheusConnector(make_spec(ConnectionKind.PROMETHEUS, fixture_server))
    ends = [[scope.start.timestamp(), "0.5"], [scope.end.timestamp(), "0.5"]]

    async def answer(query, *_):
        label = {"instance": "10.0.0.1:9100"} if "node_cpu_seconds_total" in query else {"node": "n1"}
        return [{"metric": label, "values": ends}]

    connector.range_query = answer
    metric = next(m for m in CATALOG if m.key == "node_cpu_utilization")
    items = await connector._collect_metric(metric, scope, 15, "60s")
    assert [i.resource for i in items] == ["node/10.0.0.1:9100"]  # Not the same node twice.
    await connector.aclose()


async def test_prometheus_scope_and_mapping_are_applied(fixture_server) -> None:
    connector = PrometheusConnector(
        make_spec(
            ConnectionKind.PROMETHEUS,
            fixture_server,
            service_label="app",
            scope_selector='namespace="shop"',
            metric_mappings={"bandwidth_capacity": "my_capacity{$scope}"},
        )
    )
    by_key = {m.key: m for m in CATALOG}
    assert connector._queries(by_key["request_rate"], "60s") == [
        'sum by (app) (rate(http_requests_total{namespace="shop"}[60s]))'
    ]
    assert connector._queries(by_key["bandwidth_capacity"], "60s") == ['my_capacity{namespace="shop"}']
    await connector.aclose()


def test_catalog_queries_render_without_leftovers() -> None:
    for metric in CATALOG:
        for template in metric.queries:
            query = metric.render("service", 'env="x"', "60s", template)
            assert (
                "$" not in query
                and query.count("(") == query.count(")")
                and query.count("{") == query.count("}")
            )


# --- Kubernetes ---


async def test_kubernetes_state(fixture_server, scope) -> None:
    fixture_server.scenario = "degraded"
    result = await collect(ConnectionKind.KUBERNETES, fixture_server, scope)
    engine = next(e for e in result.evidence if e.kind == "workload" and e.component == "inference-engine")
    assert (engine.data["desired"], engine.data["ready"], engine.data["restarts"]) == (2, 1, 4)
    assert engine.data["termination_reasons"] == {"OOMKilled": 1}
    assert engine.data["services"] == ["inference-engine"]
    event = next(e for e in result.evidence if e.kind == "warning_event")
    assert event.component == "inference-engine" and event.data["count"] == 6
    first, second = (e.data for e in result.evidence if e.kind == "node")
    assert (first["requested_cpu"], second["requested_cpu"]) == (1.0, 1.5)
    assert first["roles"] == ["worker"] and "10.0.0.11" in first["addresses"]
    assert "kubernetes_metrics_api" in result.missing_metrics


async def test_kubernetes_only_reads(fixture_server, scope) -> None:
    await collect(ConnectionKind.KUBERNETES, fixture_server, scope, collect_logs=True)
    assert {method for method, _ in fixture_server.requests} == {"GET"}


async def test_kubernetes_partial_permissions(fixture_server, scope) -> None:
    fixture_server.fail_paths = {"/apis/autoscaling": 403, "/api/v1/nodes": 403}
    result = await collect(ConnectionKind.KUBERNETES, fixture_server, scope)
    assert {i.code for i in result.issues} == {"unauthorized"}
    assert any(e.kind == "workload" for e in result.evidence)


async def test_kubernetes_logs(fixture_server, scope) -> None:
    fixture_server.scenario = "degraded"
    result = await collect(ConnectionKind.KUBERNETES, fixture_server, scope, collect_logs=True)
    logs = {e.component: e for e in result.evidence if e.kind == "log_summary"}
    assert logs["chat-gateway"].data["symptoms"]["timeout"]["count"] >= 24


def test_kubeconfig_with_exec_plugin_is_refused(tmp_path, monkeypatch) -> None:
    from app.connectors import kubernetes

    (tmp_path / "bad").write_text("users: [{name: a, user: {exec: {command: calc}}}]")
    monkeypatch.setattr(kubernetes, "get_settings", lambda: type("S", (), {"kubeconfig_dir": tmp_path})())
    with pytest.raises(ConnectorError, match="exec"):
        load_kubeconfig("bad")
    with pytest.raises(ConnectorError, match="No kubeconfig"):
        load_kubeconfig("../outside")


@pytest.mark.parametrize(
    ("ready", "seconds_after_start", "startup"),
    [(True, 2, 1), (True, 600, 0), (True, -5, 0), (False, 2, 0)],
)
def test_probe_failures_during_startup_are_marked(scope, ready, seconds_after_start, startup) -> None:
    """Found on a real cluster: a normal rollout was reported as failing health checks."""
    started = scope.start + timedelta(minutes=1)
    pod = {
        "metadata": {"name": "web-1", "ownerReferences": []},
        "status": {
            "conditions": [{"type": "Ready", "status": str(ready)}],
            "containerStatuses": [{"state": {"running": {"startedAt": started.isoformat()}}}],
        },
    }
    event = {
        "type": "Warning",
        "reason": "Unhealthy",
        "metadata": {},
        "lastTimestamp": (started + timedelta(seconds=seconds_after_start)).isoformat(),
        "involvedObject": {"name": "web-1"},
        "message": "Readiness probe failed",
    }
    connector = KubernetesConnector(
        ConnectionSpec(
            "c", "k", ConnectionKind.KUBERNETES, {"api_server": "http://127.0.0.1:1", "namespaces": ["demo"]}
        )
    )
    [item] = connector._events("demo", [event], [pod], scope)
    assert (item.data["count"], item.data["transient_count"]) == (1, startup)


def test_events_of_removed_pods_belong_to_their_workload(scope) -> None:
    pod = {
        "metadata": {
            "name": "web-6f8d9c7b54-aaaaa",
            "ownerReferences": [{"kind": "ReplicaSet", "name": "web-6f8d9c7b54", "controller": True}],
        }
    }
    event = {
        "type": "Warning",
        "metadata": {},
        "lastTimestamp": scope.end.isoformat(),
        "involvedObject": {"kind": "Pod", "name": "web-77449f587-47d4m"},
    }
    connector = KubernetesConnector(
        ConnectionSpec(
            "c", "k", ConnectionKind.KUBERNETES, {"api_server": "http://127.0.0.1:1", "namespaces": ["demo"]}
        )
    )
    events = [{**event, "reason": "Unhealthy"}, {**event, "reason": "FailedScheduling"}]
    items = {i.data["reason"]: i for i in connector._events("demo", events, [pod], scope)}
    assert {i.component for i in items.values()} == {"web"}
    assert items["Unhealthy"].data["transient_count"] == 1
    assert items["FailedScheduling"].data["transient_count"] == 0


def test_kubernetes_ca_file_is_removed() -> None:
    import asyncio

    connector = KubernetesConnector(
        ConnectionSpec(
            "c",
            "k",
            ConnectionKind.KUBERNETES,
            {"api_server": "https://x", "namespaces": ["demo"], "ca_certificate": "", "verify_tls": True},
        )
    )
    asyncio.run(connector.aclose())
    assert connector._ca_file is None


# --- Logs ---


@pytest.mark.parametrize("kind", [ConnectionKind.ELASTICSEARCH, ConnectionKind.SPLUNK])
async def test_logs_are_summarized_and_redacted(kind, fixture_server, scope) -> None:
    fixture_server.scenario = "degraded"
    result = await collect(kind, fixture_server, scope)
    logs = {e.component: e for e in result.evidence}
    assert logs["chat-gateway"].data["symptoms"]["timeout"]["count"] == 24
    assert set(logs["inference-engine"].data["symptoms"]) == {"resource_exhaustion"}
    stored = json.dumps([e.model_dump(mode="json") for e in result.evidence])
    for secret in ("abcdef1234567890SECRET", "hunter2", "ops@example.com"):
        assert secret not in stored
    timeouts = next(t for t in logs["chat-gateway"].data["templates"] if t["symptom"] == "timeout")
    assert timeouts["count"] == 24  # Lines that differ only in numbers share one template.


async def test_log_truncation_is_reported(fixture_server, scope) -> None:
    fixture_server.scenario = "degraded"
    result = await collect(
        ConnectionKind.ELASTICSEARCH, fixture_server, scope.model_copy(update={"max_log_records": 10})
    )
    assert all(e.data["truncated"] for e in result.evidence)


@pytest.mark.parametrize(
    ("level", "message", "expected"),
    [
        ("error", "context deadline exceeded", "timeout"),
        ("error", "dial tcp: connection refused", "dependency_failure"),
        ("warning", "worker pool exhausted", "resource_exhaustion"),
        ("error", "panic: nil pointer", "crash"),
        ("error", "something odd", "application_error"),
        ("warning", "something odd", None),
        ("info", "timeout set to 5", None),
    ],
)
def test_symptoms(level, message, expected) -> None:
    assert classify(LogRecord(datetime.now(UTC), "s", level, message)) == expected


def test_levels_and_timestamps() -> None:
    assert normalize_level("FATAL") == "error"
    assert normalize_level(None, "WARN disk") == "warning"
    default = datetime(2026, 1, 1, tzinfo=UTC)
    assert parse_timestamp("2026-01-02T03:04:05.123456789Z", default).microsecond == 123456
    assert parse_timestamp("nonsense", default) == default
    assert parse_timestamp(1767225600000, default) == default + timedelta(0)


def test_saturation_counts_only_containers_with_a_limit() -> None:
    """After a rollout, the last values of removed pods stay visible. Divided by the limits of the new pods alone, they made
    50% look like 146%."""
    for key in ("cpu_saturation", "memory_saturation"):
        metric = next(m for m in CATALOG if m.key == key)
        container_queries = [q for q in metric.queries if "container_" in q]
        assert len(container_queries) == 2
        for query in container_queries:
            usage, limit = query.split(" / sum by ")
            assert (
                "and on (namespace, pod, container)" in usage
                and "and on (namespace, pod, container)" in limit
            )
