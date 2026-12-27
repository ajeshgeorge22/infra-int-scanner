"""Read-only Kubernetes collection. Only get and list calls are ever made."""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

import yaml
from kubernetes import client
from kubernetes import config as kube_config
from kubernetes.client.exceptions import ApiException
from pydantic import Field, field_validator, model_validator
from urllib3.exceptions import HTTPError

from app.config import get_settings
from app.connectors.base import FIXTURE_HEADER, ConnectionSpec, Connector, ConnectorConfig, ConnectorError
from app.connectors.logs import LogRecord, normalize_level, parse_timestamp, summarize_logs
from app.models.domain import (
    CollectionResult,
    CollectionScope,
    ConnectionKind,
    ConnectionTest,
    EvidenceItem,
)
from app.models.quantity import parse_bytes, parse_cpu
from app.security import redact, safe_url

PAGE_SIZE = 250
MAX_PAGES = 8
ROLE_LABEL = "node-role.kubernetes.io/"
LOG_POD_LIMIT = 20
LOG_BYTES_PER_POD = 200_000
REPLICA_SUFFIX = re.compile(r"-[a-z0-9]{6,10}-[a-z0-9]{5}$")
# Probes often fail until a program listens. Failures this soon after a start are normal if the pod is ready now.
# The same goes for pods that a rollout has already removed.
STARTUP_SECONDS = 60


def _ready_since(pod: dict[str, Any]) -> datetime | None:
    """When the last container of a pod that is ready now was started."""
    status = pod.get("status", {})
    if not any(
        c.get("type") == "Ready" and c.get("status") == "True" for c in status.get("conditions") or []
    ):
        return None
    unknown = datetime.min.replace(tzinfo=UTC)
    starts = [
        parse_timestamp(c.get("state", {}).get("running", {}).get("startedAt"), unknown)
        for c in status.get("containerStatuses") or []
    ]
    return None if not starts or unknown in starts else max(starts)


class KubernetesConfig(ConnectorConfig):
    auth: Literal["token", "kubeconfig", "in_cluster"] = "token"
    api_server: str | None = None
    ca_certificate: str | None = Field(None, description="PEM text of the cluster CA")
    verify_tls: bool = True
    kubeconfig_file: str | None = Field(None, description="File name inside KUBECONFIG_DIR")
    context: str | None = None
    namespaces: list[str] = Field(min_length=1, max_length=20)
    include_nodes: bool = True
    collect_logs: bool = False

    @field_validator("namespaces")
    @classmethod
    def _names(cls, value: list[str]) -> list[str]:
        for name in value:
            if not re.fullmatch(r"[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?", name):
                raise ValueError(f"{name!r} is not a valid namespace name")
        return list(dict.fromkeys(value))

    @model_validator(mode="after")
    def _auth_fields(self) -> KubernetesConfig:
        if self.auth == "token" and not (self.api_server or "").startswith(("https://", "http://")):
            raise ValueError("api_server must be a URL when auth is 'token'")
        if self.auth == "kubeconfig" and not self.kubeconfig_file:
            raise ValueError("kubeconfig_file is required when auth is 'kubeconfig'")
        return self


def load_kubeconfig(name: str) -> dict[str, Any]:
    """Load a kubeconfig from the allowed directory, refusing plugins that would run commands."""
    root = get_settings().kubeconfig_dir
    if root is None:
        raise ConnectorError(
            "invalid_config", "KUBECONFIG_DIR is not set, so kubeconfig files cannot be used."
        )
    path = (root / name).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ConnectorError("invalid_config", f"No kubeconfig named {name!r} in KUBECONFIG_DIR.")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ConnectorError("invalid_config", "The kubeconfig file is not valid.")
    for user in data.get("users") or []:
        if {"exec", "auth-provider"} & set(user.get("user") or {}):
            raise ConnectorError(
                "invalid_config",
                "Kubeconfig files with exec or auth-provider plugins are refused because they run local commands. "
                "Use a read-only service account token instead.",
            )
    return data


class KubernetesConnector(Connector):
    kind = ConnectionKind.KUBERNETES
    config_model = KubernetesConfig
    secret_fields = ("token",)
    config: KubernetesConfig

    def __init__(self, spec: ConnectionSpec) -> None:
        super().__init__(spec)
        self._ca_file: Path | None = None
        self._api = client.ApiClient(self._client_config())
        self.core = client.CoreV1Api(self._api)
        self.apps = client.AppsV1Api(self._api)
        self.autoscaling = client.AutoscalingV2Api(self._api)
        self.custom = client.CustomObjectsApi(self._api)

    def _client_config(self) -> client.Configuration:
        cfg = client.Configuration()
        if self.config.auth == "in_cluster":
            try:
                kube_config.load_incluster_config(client_configuration=cfg)
            except kube_config.ConfigException as exc:
                raise ConnectorError(
                    "invalid_config", "The platform is not running inside a cluster."
                ) from exc
        elif self.config.auth == "kubeconfig":
            try:
                kube_config.load_kube_config_from_dict(
                    load_kubeconfig(self.config.kubeconfig_file or ""),
                    context=self.config.context,
                    client_configuration=cfg,
                )
            except kube_config.ConfigException as exc:
                raise ConnectorError("invalid_config", f"The kubeconfig could not be loaded: {exc}") from exc
        else:
            cfg.host = (self.config.api_server or "").rstrip("/")
            if token := self.spec.secrets.get("token"):
                cfg.api_key = {"authorization": f"Bearer {token}"}
            if self.config.ca_certificate:
                with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as handle:
                    handle.write(self.config.ca_certificate)
                self._ca_file = Path(handle.name)
                cfg.ssl_ca_cert = handle.name
        cfg.verify_ssl = self.config.verify_tls
        cfg.retries = False
        return cfg

    async def aclose(self) -> None:
        self._api.close()
        if self._ca_file:
            self._ca_file.unlink(missing_ok=True)

    # --- API access ---

    async def _call(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> dict[str, Any]:
        def run() -> dict[str, Any]:
            response = fn(
                *args, _preload_content=False, _request_timeout=self.config.timeout_seconds, **kwargs
            )
            if FIXTURE_HEADER in {k.lower() for k in response.headers}:
                self.fixture = True
            return json.loads(response.data)

        what = getattr(fn, "__name__", "request").replace("_", " ")
        try:
            return await asyncio.to_thread(run)
        except ApiException as exc:
            if exc.status in (401, 403):
                raise ConnectorError(
                    "unauthorized", f"The Kubernetes API denied: {what} (HTTP {exc.status})."
                ) from exc
            if exc.status == 404:
                raise ConnectorError("not_found", f"The Kubernetes API has no resource for: {what}.") from exc
            raise ConnectorError(
                "server_error", f"The Kubernetes API returned HTTP {exc.status} for: {what}.", retryable=True
            ) from exc
        except HTTPError as exc:
            raise ConnectorError(
                "unreachable",
                f"Could not reach the Kubernetes API at {safe_url(self._api.configuration.host)} ({type(exc).__name__}).",
                retryable=True,
            ) from exc
        except ValueError as exc:
            raise ConnectorError("invalid_response", "The Kubernetes API returned invalid JSON.") from exc

    async def _list(self, fn: Callable[..., Any], *args: Any) -> tuple[list[dict[str, Any]], bool]:
        items: list[dict[str, Any]] = []
        token: str | None = None
        for _ in range(MAX_PAGES):
            page = await self._call(fn, *args, limit=PAGE_SIZE, **({"_continue": token} if token else {}))
            items.extend(page.get("items") or [])
            token = (page.get("metadata") or {}).get("continue")
            if not token:
                return items, False
        return items, True

    async def test_connection(self) -> ConnectionTest:
        started = time.perf_counter()
        counts = {}
        for ns in self.config.namespaces:
            page = await self._call(self.core.list_namespaced_pod, ns, limit=1)
            counts[ns] = len(page.get("items") or []) + (
                (page.get("metadata") or {}).get("remainingItemCount") or 0
            )
        return ConnectionTest(
            ok=True,
            message="Connected. Pods visible: " + ", ".join(f"{ns} {n}" for ns, n in counts.items()) + ".",
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            details={"pods": counts, "fixture": self.fixture},
        )

    # --- Collection ---

    async def collect(self, scope: CollectionScope) -> CollectionResult:
        result = CollectionResult()
        all_pods: list[dict[str, Any]] = []
        for ns in self.config.namespaces:
            all_pods += await self._collect_namespace(ns, scope, result)
        if self.config.include_nodes:
            await self._collect_nodes(all_pods, result)
        if self.config.collect_logs:
            await self._collect_logs(all_pods, scope, result)
        return result

    async def _collect_namespace(
        self, ns: str, scope: CollectionScope, result: CollectionResult
    ) -> list[dict[str, Any]]:
        listers: dict[str, Callable[..., Any]] = {
            "pods": self.core.list_namespaced_pod,
            "Deployment": self.apps.list_namespaced_deployment,
            "StatefulSet": self.apps.list_namespaced_stateful_set,
            "DaemonSet": self.apps.list_namespaced_daemon_set,
            "services": self.core.list_namespaced_service,
            "hpas": self.autoscaling.list_namespaced_horizontal_pod_autoscaler,
            "pvcs": self.core.list_namespaced_persistent_volume_claim,
            "events": self.core.list_namespaced_event,
        }
        answers = await asyncio.gather(
            *(self._list(fn, ns) for fn in listers.values()), return_exceptions=True
        )
        data: dict[str, list[dict[str, Any]]] = {}
        failures: list[ConnectorError] = []
        for name, answer in zip(listers, answers, strict=True):
            if isinstance(answer, ConnectorError):
                failures.append(answer)
                issue = answer.as_issue(self.spec.name)
                issue.message = f"{name} in {ns}: {issue.message}"
                result.issues.append(issue)
                data[name] = []
            elif isinstance(answer, BaseException):
                raise answer
            else:
                data[name] = answer[0]
                if answer[1]:
                    result.issues.append(
                        ConnectorError(
                            "truncated", f"{name} in {ns}: only the first {len(answer[0])} were read."
                        ).as_issue(self.spec.name)
                    )
        if len(failures) == len(listers):
            result.issues.clear()
            raise failures[0]

        now = datetime.now(UTC)
        owned = self._pods_by_workload(data["pods"])
        for kind in ("Deployment", "StatefulSet", "DaemonSet"):
            for obj in data[kind]:
                result.evidence.append(
                    self._workload(
                        kind, ns, obj, owned.get((kind, obj["metadata"]["name"]), []), data["services"], now
                    )
                )
        for svc in data["services"]:
            spec = svc.get("spec", {})
            result.evidence.append(
                self._item(
                    "service",
                    f"{ns}/{svc['metadata']['name']}",
                    f"Service {svc['metadata']['name']}",
                    now,
                    {
                        "namespace": ns,
                        "type": spec.get("type"),
                        "ports": [p.get("port") for p in spec.get("ports") or []],
                        "selector": spec.get("selector") or {},
                    },
                    f"/api/v1/namespaces/{ns}/services",
                )
            )
        for hpa in data["hpas"]:
            spec, status = hpa.get("spec", {}), hpa.get("status", {})
            target = spec.get("scaleTargetRef", {}).get("name", "")
            result.evidence.append(
                self._item(
                    "hpa",
                    f"{ns}/{target}",
                    f"Autoscaler for {target}",
                    now,
                    {
                        "namespace": ns,
                        "min": spec.get("minReplicas", 1),
                        "max": spec.get("maxReplicas"),
                        "current": status.get("currentReplicas", 0),
                        "desired": status.get("desiredReplicas", 0),
                        "conditions": {c["type"]: c["status"] for c in status.get("conditions") or []},
                    },
                    f"/apis/autoscaling/v2/namespaces/{ns}/horizontalpodautoscalers",
                )
            )
        for pvc in data["pvcs"]:
            name = pvc["metadata"]["name"]
            result.evidence.append(
                self._item(
                    "volume_claim",
                    f"{ns}/{name}",
                    f"Volume claim {name}",
                    now,
                    {
                        "namespace": ns,
                        "phase": pvc.get("status", {}).get("phase"),
                        "capacity_bytes": parse_bytes(
                            (pvc.get("status", {}).get("capacity") or {}).get("storage")
                        ),
                    },
                    f"/api/v1/namespaces/{ns}/persistentvolumeclaims",
                )
            )
        result.evidence.extend(self._events(ns, data["events"], data["pods"], scope))
        return data["pods"]

    def _item(
        self,
        kind: str,
        resource: str,
        title: str,
        now: datetime,
        data: dict[str, Any],
        path: str,
        **extra: Any,
    ) -> EvidenceItem:
        return EvidenceItem(
            kind=kind,
            resource=resource,
            title=title,
            data=data,
            observed_at=now,
            provenance=self.provenance(query=f"GET {path}"),
            **extra,
        )

    @staticmethod
    def _owner(pod: dict[str, Any]) -> tuple[str, str] | None:
        for ref in pod["metadata"].get("ownerReferences") or []:
            if ref["kind"] == "ReplicaSet":  # Named <deployment>-<template hash>.
                return "Deployment", ref["name"].rsplit("-", 1)[0]
            if ref["kind"] in ("StatefulSet", "DaemonSet"):
                return ref["kind"], ref["name"]
        return None

    def _pods_by_workload(self, pods: list[dict[str, Any]]) -> dict[tuple[str, str], list[dict[str, Any]]]:
        grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for pod in pods:
            if owner := self._owner(pod):
                grouped[owner].append(pod)
        return grouped

    def _workload(
        self,
        kind: str,
        ns: str,
        obj: dict[str, Any],
        pods: list[dict[str, Any]],
        services: list[dict[str, Any]],
        now: datetime,
    ) -> EvidenceItem:
        name = obj["metadata"]["name"]
        spec, status = obj.get("spec", {}), obj.get("status", {})
        template = spec.get("template", {})
        labels = template.get("metadata", {}).get("labels") or {}
        if kind == "DaemonSet":
            desired, ready = status.get("desiredNumberScheduled", 0), status.get("numberReady", 0)
        else:
            desired, ready = spec.get("replicas", 1), status.get("readyReplicas", 0)
        restarts, reasons, waiting = 0, Counter[str](), Counter[str]()
        last_restart: str | None = None
        for pod in pods:
            for cs in pod.get("status", {}).get("containerStatuses") or []:
                restarts += cs.get("restartCount", 0)
                for state in (cs.get("lastState") or {}, cs.get("state") or {}):
                    if ended := state.get("terminated"):
                        reasons[ended.get("reason") or "Unknown"] += 1
                        last_restart = max(last_restart or "", ended.get("finishedAt") or "") or None
                if wait := (cs.get("state") or {}).get("waiting"):
                    waiting[wait.get("reason") or "Unknown"] += 1
        return self._item(
            "workload",
            f"{ns}/{name}",
            f"{kind} {name}: {ready or 0} of {desired} replicas ready",
            now,
            {
                "namespace": ns,
                "kind": kind,
                "desired": desired,
                "ready": ready or 0,
                "updated": status.get("updatedReplicas", status.get("updatedNumberScheduled", 0)),
                "restarts": restarts,
                "termination_reasons": dict(reasons),
                "waiting_reasons": dict(waiting),
                "last_termination": last_restart,
                "nodes": sorted(
                    {p.get("spec", {}).get("nodeName") for p in pods if p.get("spec", {}).get("nodeName")}
                ),
                "containers": [self._container(c) for c in template.get("spec", {}).get("containers") or []],
                "labels": labels,
                "services": [
                    s["metadata"]["name"]
                    for s in services
                    if (sel := s.get("spec", {}).get("selector")) and sel.items() <= labels.items()
                ],
                "pods": [
                    {
                        "name": p["metadata"]["name"],
                        "phase": p.get("status", {}).get("phase"),
                        "node": p.get("spec", {}).get("nodeName"),
                        "restarts": sum(
                            c.get("restartCount", 0)
                            for c in p.get("status", {}).get("containerStatuses") or []
                        ),
                    }
                    for p in pods[:50]
                ],
            },
            f"/apis/apps/v1/namespaces/{ns}/{kind.lower()}s/{name}",
            metric="ready_replicas",
            unit="replicas",
            value=float(ready or 0),
        )

    @staticmethod
    def _container(c: dict[str, Any]) -> dict[str, Any]:
        resources = c.get("resources") or {}
        requests, limits = resources.get("requests") or {}, resources.get("limits") or {}
        return {
            "name": c.get("name"),
            "image": c.get("image"),
            "cpu_request": parse_cpu(requests.get("cpu")),
            "cpu_limit": parse_cpu(limits.get("cpu")),
            "memory_request": parse_bytes(requests.get("memory")),
            "memory_limit": parse_bytes(limits.get("memory")),
            "readiness_probe": "readinessProbe" in c,
            "liveness_probe": "livenessProbe" in c,
        }

    def _events(
        self, ns: str, events: list[dict[str, Any]], pods: list[dict[str, Any]], scope: CollectionScope
    ) -> list[EvidenceItem]:
        owner_of = {p["metadata"]["name"]: o[1] for p in pods if (o := self._owner(p))}
        owners = set(owner_of.values())
        ready_since = {p["metadata"]["name"]: _ready_since(p) for p in pods}
        grouped: dict[tuple[str, str], dict[str, Any]] = {}
        for event in events:
            if event.get("type") != "Warning":
                continue
            seen = parse_timestamp(
                event.get("lastTimestamp")
                or event.get("eventTime")
                or event["metadata"].get("creationTimestamp"),
                scope.end,
            )
            if not scope.start <= seen <= scope.end:
                continue
            obj = event.get("involvedObject", {})
            name = obj.get("name", "unknown")
            removed = obj.get("kind") == "Pod" and name not in owner_of
            # A removed pod has no owner reference left to read, but its name still tells the workload.
            former = REPLICA_SUFFIX.sub("", name)
            target = owner_of.get(name) or (former if removed and former in owners else name)
            entry = grouped.setdefault(
                (event.get("reason", "Unknown"), target),
                {
                    "count": 0,
                    "transient_count": 0,
                    "first": seen,
                    "last": seen,
                    "message": redact(str(event.get("message", ""))[:300]),
                },
            )
            count = event.get("count") or 1
            entry["count"] += count
            started = ready_since.get(name)
            starting = started and 0 <= (seen - started).total_seconds() <= STARTUP_SECONDS
            if event.get("reason") == "Unhealthy" and (starting or (removed and former in owners)):
                entry["transient_count"] += count
            entry["first"], entry["last"] = min(entry["first"], seen), max(entry["last"], seen)
        return [
            self._item(
                "warning_event",
                f"{ns}/{target}",
                f"Kubernetes warning {reason} on {target}",
                entry["last"],
                {
                    "namespace": ns,
                    "reason": reason,
                    "count": entry["count"],
                    "transient_count": entry["transient_count"],
                    "message": entry["message"],
                },
                f"/api/v1/namespaces/{ns}/events",
                value=float(entry["count"]),
                unit="events",
                window_start=entry["first"],
                window_end=entry["last"],
            )
            for (reason, target), entry in grouped.items()
        ]

    async def _collect_nodes(self, pods: list[dict[str, Any]], result: CollectionResult) -> None:
        try:
            nodes, _ = await self._list(self.core.list_node)
        except ConnectorError as exc:
            result.issues.append(exc.as_issue(self.spec.name))
            return
        requested: dict[str, dict[str, float]] = defaultdict(lambda: {"cpu": 0.0, "memory": 0.0})
        for pod in pods:
            node = pod.get("spec", {}).get("nodeName")
            if not node or pod.get("status", {}).get("phase") in ("Succeeded", "Failed"):
                continue
            for container in pod["spec"].get("containers") or []:
                requests = (container.get("resources") or {}).get("requests") or {}
                requested[node]["cpu"] += parse_cpu(requests.get("cpu")) or 0
                requested[node]["memory"] += parse_bytes(requests.get("memory")) or 0
        usage: dict[str, dict[str, float | None]] = {}
        try:
            answer: Any = await asyncio.to_thread(
                self.custom.list_cluster_custom_object,
                "metrics.k8s.io",
                "v1beta1",
                "nodes",
                _request_timeout=self.config.timeout_seconds,
            )
            for entry in answer.get("items", []):
                usage[entry["metadata"]["name"]] = {
                    "cpu": parse_cpu(entry["usage"].get("cpu")),
                    "memory": parse_bytes(entry["usage"].get("memory")),
                }
        except (ApiException, HTTPError, AttributeError):
            result.missing_metrics.append("kubernetes_metrics_api")
        now = datetime.now(UTC)
        for node in nodes:
            name = node["metadata"]["name"]
            status = node.get("status", {})
            conditions = {c["type"]: c["status"] for c in status.get("conditions") or []}
            allocatable = status.get("allocatable") or {}
            result.evidence.append(
                self._item(
                    "node",
                    f"node/{name}",
                    f"Node {name}: {'ready' if conditions.get('Ready') == 'True' else 'not ready'}",
                    now,
                    {
                        "conditions": conditions,
                        "allocatable_cpu": parse_cpu(allocatable.get("cpu")),
                        "allocatable_memory": parse_bytes(allocatable.get("memory")),
                        "requested_cpu": round(requested[name]["cpu"], 3),
                        "requested_memory": requested[name]["memory"],
                        "requests_scope": self.config.namespaces,
                        "usage": usage.get(name),
                        "unschedulable": bool(node.get("spec", {}).get("unschedulable")),
                        "kubelet": status.get("nodeInfo", {}).get("kubeletVersion"),
                        "addresses": [a["address"] for a in status.get("addresses") or []],
                        "roles": sorted(
                            label.removeprefix(ROLE_LABEL)
                            for label in node["metadata"].get("labels") or {}
                            if label.startswith(ROLE_LABEL)
                        ),
                    },
                    f"/api/v1/nodes/{name}",
                )
            )

    async def _collect_logs(
        self, pods: list[dict[str, Any]], scope: CollectionScope, result: CollectionResult
    ) -> None:
        # Pods with restarts first, since they are the most likely to explain a problem.
        def restarts(pod: dict[str, Any]) -> int:
            return sum(c.get("restartCount", 0) for c in pod.get("status", {}).get("containerStatuses") or [])

        chosen = sorted(pods, key=restarts, reverse=True)[:LOG_POD_LIMIT]
        if not chosen:
            return
        per_pod = max(50, scope.max_log_records // len(chosen))
        records: list[LogRecord] = []
        truncated = len(pods) > len(chosen)

        def read(pod: dict[str, Any], container: str) -> str:
            response: Any = self.core.read_namespaced_pod_log(
                pod["metadata"]["name"],
                pod["metadata"]["namespace"],
                container=container,
                timestamps=True,
                since_seconds=scope.window_seconds,
                tail_lines=per_pod,
                limit_bytes=LOG_BYTES_PER_POD,
                _preload_content=False,
                _request_timeout=self.config.timeout_seconds,
            )
            return response.data.decode(errors="replace")

        for pod in chosen:
            owner = self._owner(pod)
            service = owner[1] if owner else pod["metadata"]["name"]
            for container in pod.get("spec", {}).get("containers") or []:
                try:
                    text = await asyncio.to_thread(read, pod, container["name"])
                except (ApiException, HTTPError) as exc:
                    status = getattr(exc, "status", None)
                    if status == 400:  # The container has not started, so it has no logs yet.
                        continue
                    result.issues.append(
                        ConnectorError(
                            "logs_unavailable",
                            f"Logs of {pod['metadata']['name']} could not be read ({status or type(exc).__name__}).",
                        ).as_issue(self.spec.name)
                    )
                    continue
                lines = text.splitlines()
                truncated = truncated or len(lines) >= per_pod
                for line in lines:
                    stamp, _, message = line.partition(" ")
                    level = None
                    if message.startswith("{"):
                        try:
                            parsed = json.loads(message)
                            level = parsed.get("level") or parsed.get("log.level")
                            message = str(parsed.get("message") or parsed.get("msg") or message)
                        except (ValueError, AttributeError):
                            pass
                    records.append(
                        LogRecord(
                            parse_timestamp(stamp, scope.end),
                            service,
                            normalize_level(level, message),
                            message,
                        )
                    )
        result.evidence.extend(
            summarize_logs(
                records,
                start=scope.start,
                end=scope.end,
                truncated=truncated,
                provenance=self.provenance(query="GET pod logs, bounded by time, lines and bytes"),
            )
        )
