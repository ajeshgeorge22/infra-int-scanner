"""Corrective measures for every rule.

The text is fixed per rule. Figures in it are calculated from the evidence of the scan, and examples are only written
when the affected workload was seen in Kubernetes. Nothing here is ever executed: commands are read-only checks that a
person can copy, and changes are shown as manifest fragments.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable
from dataclasses import dataclass

from app.agents.base import AgentContext, fmt, stat
from app.models.domain import EvidenceItem, Finding, Remediation

# Names reach commands and manifests that people copy, so anything unusual is left out rather than escaped.
_SAFE_NAME = re.compile(r"[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?")
_MIB = 2**20
_TARGET_USE = 0.6  # Share of a limit that leaves room for peaks and for losing a replica.


@dataclass(frozen=True)
class Guide:
    steps: tuple[str, ...]
    optimization: str
    verify: str
    # Kubernetes only. Placeholders: {name}, {namespace}, {kind}.
    commands: tuple[str, ...] = ()
    example: Callable[[Target], tuple[str, list[str]] | None] | None = None


@dataclass
class Target:
    """The affected workload as Kubernetes reports it, with what was measured about it."""

    name: str
    workload: EvidenceItem
    ctx: AgentContext

    def measured(self, metric: str, name: str) -> float | None:
        item = self.ctx.series_for(metric, self.name)
        return stat(item, name) if item else None

    @property
    def containers(self) -> list[dict]:
        return [c for c in self.workload.data["containers"] if _SAFE_NAME.fullmatch(c["name"] or "")]

    @property
    def replicas(self) -> int:
        return max(1, self.workload.data["ready"])


def _cores(value: float) -> str:
    """CPU in steps of 10 millicores, rounded up."""
    return f"{max(1, math.ceil(value * 100 - 1e-9)) * 10}m"


def _mebibytes(value: float) -> str:
    """Memory in steps of 16 MiB, rounded up."""
    return f"{max(1, math.ceil(value / _MIB / 16 - 1e-9)) * 16}Mi"


def _pod_fragment(target: Target, body: str) -> str:
    """A manifest fragment for the pod template, with `body` indented below it."""
    head = (
        f"apiVersion: apps/v1\nkind: {target.workload.data['kind']}\n"
        f"metadata: {{ name: {target.name}, namespace: {target.workload.data['namespace']} }}\n"
        "spec:\n  template:\n    spec:\n"
    )
    return head + "\n".join(f"      {line}" for line in body.splitlines())


def _at_limit(peak: float) -> list[str]:
    """Throttled CPU use cannot rise further, so it hides how much more would be needed."""
    if peak < 0.95:
        return []
    return [
        "CPU use cannot go above its limit, so the real demand may be higher. Scan again after the change."
    ]


def _limit_example(target: Target, resource: str) -> tuple[str, list[str]] | None:
    """A new limit for a single-container workload that would put the measured peak at the target share."""
    peak = target.measured(f"{resource}_saturation", "max")
    if len(target.containers) != 1 or not peak:
        return None
    container = target.containers[0]
    limit = container[f"{resource}_limit"]
    if not limit or peak <= _TARGET_USE:
        return None
    wanted = limit * peak / _TARGET_USE
    text = _cores(wanted) if resource == "cpu" else _mebibytes(wanted)
    unit = "cores" if resource == "cpu" else "bytes"
    note = (
        f"The limit is now {fmt(limit, unit)} and use peaked at {fmt(peak, 'ratio')} of it. With {text}, the same peak "
        f"would be about {_TARGET_USE:.0%}."
    )
    body = (
        f"containers:\n  - name: {container['name']}\n    resources:\n      limits: {{ {resource}: {text} }}"
    )
    return _pod_fragment(target, body), [note, *(_at_limit(peak) if resource == "cpu" else [])]


def _memory_limit(target: Target) -> tuple[str, list[str]] | None:
    return _limit_example(target, "memory")


def _more_replicas(target: Target) -> tuple[str, list[str]] | None:
    use = target.measured("cpu_saturation", "recent_avg")
    if target.workload.data["kind"] == "DaemonSet" or not use:
        return None
    now = target.replicas
    wanted = math.ceil(now * use / _TARGET_USE - 1e-9)
    if wanted <= now:
        return None
    note = (
        f"{now} {'replica' if now == 1 else 'replicas'} averaged {fmt(use, 'ratio')} of the CPU limit. {wanted} replicas would "
        f"bring the measured load to about {use * now / wanted:.0%} each, if requests spread evenly."
    )
    data = target.workload.data
    return (
        f"apiVersion: apps/v1\nkind: {data['kind']}\n"
        f"metadata: {{ name: {target.name}, namespace: {data['namespace']} }}\nspec:\n  replicas: {wanted}",
        [note, *_at_limit(target.measured("cpu_saturation", "max") or use)],
    )


def _two_replicas(target: Target) -> tuple[str, list[str]] | None:
    if target.workload.data["kind"] != "Deployment":
        return None
    data = target.workload.data
    return (
        f"apiVersion: apps/v1\nkind: Deployment\nmetadata: {{ name: {target.name}, namespace: {data['namespace']} }}\n"
        "spec:\n  replicas: 2",
        ["Only for services that can run more than once at the same time. Storage needs replication first."],
    )


def _spread(target: Target) -> tuple[str, list[str]] | None:
    app = (target.workload.data.get("labels") or {}).get("app")
    if not app or not _SAFE_NAME.fullmatch(app):
        return None
    body = (
        "topologySpreadConstraints:\n  - maxSkew: 1\n    topologyKey: kubernetes.io/hostname\n"
        f"    whenUnsatisfiable: ScheduleAnyway\n    labelSelector: {{ matchLabels: {{ app: {app} }} }}"
    )
    return _pod_fragment(target, body), []


def _limits(target: Target) -> tuple[str, list[str]] | None:
    """Requests and limits from measured use, for a workload with one container."""
    if len(target.containers) != 1:
        return None
    cpu, cpu_peak = target.measured("cpu_usage", "p95"), target.measured("cpu_usage", "max")
    memory = target.measured("memory_usage", "max")
    if cpu is None or cpu_peak is None or memory is None:
        return None
    each, peak, bytes_each = (v / target.replicas for v in (cpu, cpu_peak, memory))
    body = (
        f"containers:\n  - name: {target.containers[0]['name']}\n    resources:\n"
        f"      requests: {{ cpu: {_cores(max(each, 0.01))}, memory: {_mebibytes(bytes_each * 1.2)} }}\n"
        f"      limits: {{ cpu: {_cores(max(peak * 2, 0.1))}, memory: {_mebibytes(bytes_each * 2)} }}"
    )
    note = (
        f"Based on this scan: p95 CPU use of {fmt(each, 'cores')} and peak memory use of {fmt(bytes_each, 'bytes')} per "
        "replica. Peaks outside the scan window are not covered, so check them before applying the values."
    )
    return _pod_fragment(target, body), [note]


def _probes(target: Target) -> tuple[str, list[str]] | None:
    missing = [c for c in target.containers if not (c["readiness_probe"] and c["liveness_probe"])]
    if not missing:
        return None
    body = "containers:"
    for c in missing[:3]:
        body += f"\n  - name: {c['name']}"
        if not c["readiness_probe"]:
            body += "\n    readinessProbe: { httpGet: { path: /READY_PATH, port: PORT }, periodSeconds: 10 }"
        if not c["liveness_probe"]:
            body += "\n    livenessProbe: { httpGet: { path: /LIVE_PATH, port: PORT }, periodSeconds: 10, timeoutSeconds: 5 }"
    return _pod_fragment(target, body), [
        "Replace the capital-letter parts: the scan cannot know which paths and ports your service offers."
    ]


def _autoscaler(target: Target) -> tuple[str, list[str]] | None:
    if target.workload.data["kind"] != "Deployment":
        return None
    low = max(2, target.workload.data["desired"])
    return (
        "apiVersion: autoscaling/v2\nkind: HorizontalPodAutoscaler\n"
        f"metadata: {{ name: {target.name}, namespace: {target.workload.data['namespace']} }}\nspec:\n"
        f"  scaleTargetRef: {{ apiVersion: apps/v1, kind: Deployment, name: {target.name} }}\n"
        f"  minReplicas: {low}\n  maxReplicas: {low * 2}\n  metrics:\n"
        "    - type: Resource\n      resource: { name: cpu, target: { type: Utilization, averageUtilization: 70 } }",
        [
            "The target is a share of the CPU request, so the containers need a CPU request. The cluster also needs the "
            "metrics server."
        ],
    )


_LOGS = "kubectl logs -n {namespace} {kind}/{name} --since=30m --tail=200"
_PODS = "kubectl get pods -n {namespace} -o wide"
_DESCRIBE = "kubectl describe {kind}/{name} -n {namespace}"
_EVENTS = "kubectl get events -n {namespace} --sort-by=.lastTimestamp"
_ROLLOUT = "kubectl rollout history {kind}/{name} -n {namespace}"
_PREVIOUS = "kubectl logs -n {namespace} {kind}/{name} --previous --tail=200"
_NODE = "kubectl describe node {name}"

GUIDES: dict[str, Guide] = {
    # --- Requests ---
    "error_ratio_high": Guide(
        (
            "Find the endpoint and the dependency with the most failed requests, and note when the failures began.",
            "Compare that time with deployments, configuration changes and errors of the services it calls.",
            "If a rollout started it, roll back first and look for the cause afterwards.",
            "Fix the error that appears first in the logs. Later ones are often consequences.",
        ),
        "Retry only calls that are safe to repeat, with backoff and a limit, so that a short fault does not multiply load.",
        "The error ratio stays below its threshold for a full scan window under normal traffic.",
        (_LOGS, _ROLLOUT),
    ),
    "latency_above_objective": Guide(
        (
            "Compare latency with CPU saturation, queue depth and dependency latency in the same window.",
            "If the service waits for a dependency, fix that service first.",
            "If CPU or the queue is high, add replicas or raise the CPU limit.",
            "If none of these is high, profile the slowest endpoint.",
        ),
        "Cache repeated work and call dependencies in parallel where the order does not matter. If this duration is "
        "normal for the service, set its own objective in the environment policy.",
        "p95 latency stays below the objective under the same request rate.",
        (_LOGS,),
        _more_replicas,
    ),
    "latency_rising": Guide(
        (
            "Scan again with a longer time range to see whether the rise continues.",
            "Compare request rate, queue depth and memory over the same period.",
        ),
        "Set an alert on the trend, so that there is time to act before the objective is missed.",
        "Late-window latency returns to the early-window level.",
    ),
    "upstream_latency_high": Guide(
        (
            "Check CPU, queue depth and errors of the called service. This figure includes its working time.",
            "Compare the latency that the called service reports with this one. A large gap points to the network or to "
            "waiting for a connection.",
            "Set a timeout shorter than the caller's own deadline.",
        ),
        "Reuse connections, batch small calls and cache results that change rarely.",
        "p95 of these calls stays below the objective under the same request rate.",
        (_LOGS, _PODS),
    ),
    "connection_errors": Guide(
        (
            "Check that the called service has ready replicas and listens on the expected port.",
            "Compare the time of the errors with restarts and rollouts of that service.",
            "Review connection pool size, timeouts and network policies on the path.",
        ),
        "Add retries with backoff for calls that are safe to repeat, and a circuit breaker for longer outages.",
        "The connection error rate stays below its threshold.",
        (_LOGS, "kubectl get endpointslices -n {namespace}"),
    ),
    # --- Resources ---
    "cpu_saturated": Guide(
        (
            "Check whether the load rose or each request became more expensive.",
            "Add replicas if the work spreads across instances. Otherwise raise the CPU limit.",
            "Profile the service if CPU per request rose after a release.",
        ),
        "Add an autoscaler with a CPU target around 70%, so that capacity follows the load.",
        "Average CPU use stays below 75% of the limit at peak load.",
        ("kubectl top pods -n {namespace}", _DESCRIBE),
        _more_replicas,
    ),
    "memory_near_limit": Guide(
        (
            "Look at the memory trend. Steady growth without more load suggests a leak or an unbounded cache.",
            "If use is steady and expected, raise the limit.",
            "If it grows, bound caches and buffers, and take a heap profile.",
        ),
        "Set the memory request close to normal use, so that the scheduler places the pod where the memory exists.",
        "Peak memory use stays below 75% of the limit for a full load cycle.",
        ("kubectl top pods -n {namespace}", _DESCRIBE),
        _memory_limit,
    ),
    "memory_growth": Guide(
        (
            "Scan again over a longer window to confirm that the growth continues.",
            "Compare growth with traffic. Growth at constant traffic suggests a leak or an unbounded cache.",
            "Take two heap profiles some time apart and compare what grew.",
        ),
        "Give every cache a maximum size or a lifetime.",
        "Memory use levels off at constant load.",
        ("kubectl top pods -n {namespace}",),
    ),
    "oom_killed": Guide(
        (
            "Compare memory use before the stop with the limit.",
            "If use was legitimate, raise the limit. If it grew steadily, look for a leak first.",
            "Check that the runtime knows its limit, for example the heap size of Java or Node.js.",
        ),
        "Reduce the batch or request size that needs the most memory, or process it as a stream.",
        "No further termination with reason OOMKilled, and peak use stays below 75% of the limit.",
        (_PREVIOUS, _DESCRIBE),
        _memory_limit,
    ),
    "queue_backlog": Guide(
        (
            "Compare how fast requests arrive with how fast they finish.",
            "Add replicas or workers if the service is at its CPU limit. If it is not, raise its concurrency limit or "
            "speed up the dependency it waits for.",
            "Reject new work early once the queue passes a length that can still be served in time.",
        ),
        "Scale on queue depth instead of CPU when requests mostly wait.",
        "The queue returns to nearly zero between peaks.",
        (_LOGS, "kubectl get hpa -n {namespace}"),
        _more_replicas,
    ),
    "node_cpu_high": Guide(
        (
            "List the pods with the highest CPU use on this node.",
            "Limit or move the largest consumers, or add a node.",
            "Check that CPU requests match real use, because the scheduler plans with requests only.",
        ),
        "Spread the replicas of large services over the nodes, and keep batch jobs on their own node pool.",
        "Average CPU use of the node stays below 75% at peak load.",
        (_NODE, "kubectl top pods --all-namespaces --sort-by=cpu"),
    ),
    "node_memory_high": Guide(
        (
            "List the pods with the highest memory use on this node.",
            "Set memory limits where they are missing, and move or resize the largest consumers.",
            "Add a node if every consumer is legitimate.",
        ),
        "Set memory requests close to real use, so that the scheduler does not overfill the node.",
        "Memory use of the node stays below 75%, without a MemoryPressure condition.",
        (_NODE, "kubectl top pods --all-namespaces --sort-by=memory"),
    ),
    "node_disk_high": Guide(
        (
            "Find what fills the disk: container images, logs, or data of local volumes.",
            "Remove what is no longer needed, and limit log size and retention.",
            "Extend the disk if the remaining data is needed.",
        ),
        "Set ephemeral-storage limits on pods, and keep data that must survive on persistent volumes.",
        "Disk use of the node stays below 80%, without a DiskPressure condition.",
        (_NODE,),
    ),
    "node_requests_high": Guide(
        (
            "Compare requests with measured use on the node. The Nodes page shows both.",
            "Lower requests that are far above the peak use of their workload.",
            "Add a node if the requests are justified.",
        ),
        "Review requests regularly from measured use. Reserved but unused capacity costs money and blocks scheduling.",
        "Reserved capacity stays below 85%, and new pods can be scheduled.",
        (_NODE, "kubectl top pods --all-namespaces"),
    ),
    "node_not_ready": Guide(
        (
            "Read the conditions and events of the node for the first problem.",
            "Check the kubelet, the container runtime, the network and the disk on the node.",
            "If it does not recover, move its workloads to other nodes and replace it.",
        ),
        "Keep enough spare capacity that the remaining nodes can carry the load of one lost node.",
        "The Ready condition is True and the node's workloads are ready.",
        (_NODE, "kubectl get pods --all-namespaces --field-selector=spec.nodeName={name}"),
    ),
    "node_pressure": Guide(
        (
            "Read which resource the condition names: memory, disk or process IDs.",
            "Find the pods that use most of it, then limit or move them.",
        ),
        "Set limits for this resource on every workload, so that one pod cannot exhaust the node.",
        "The pressure condition is False and no pod is evicted.",
        (_NODE,),
    ),
    # --- Network ---
    "packet_loss": Guide(
        (
            "Check errors, drops and queue lengths of the interface on this node.",
            "Compare the drops with network load and CPU use of the node at the same time.",
            "If only one node is affected, check its driver, cable or virtual interface.",
        ),
        "Increase the receive queue of the interface if drops occur in short bursts.",
        "The drop ratio stays below its threshold under the same traffic.",
    ),
    "tcp_retransmits": Guide(
        (
            "Check whether interface drops rise at the same time.",
            "Find out whether one destination or all of them are affected.",
            "Check for overloaded links or mismatched MTU on the path.",
        ),
        "Reuse connections, because new ones recover more slowly from loss.",
        "The retransmit ratio stays below its threshold under the same traffic.",
    ),
    "network_saturated": Guide(
        (
            "Find the transfers that use most of the bandwidth.",
            "Reduce them with compression, caching or smaller responses.",
            "Move the workload to a node with more bandwidth, or spread it over several nodes.",
        ),
        "Place services that exchange much data in the same zone.",
        "Throughput stays below 75% of the measured capacity at peak load.",
    ),
    # --- Availability ---
    "instances_not_responding": Guide(
        (
            "Check whether the missing instances are stopped, restarting or unreachable.",
            "If they run, check that the metrics port and path are reachable from Prometheus.",
            "Remove targets that no longer exist from the scrape configuration.",
        ),
        "Use service discovery instead of fixed targets, so that Prometheus follows changes by itself.",
        "Every configured instance answers scrapes at the end of the window.",
        (_PODS, _DESCRIBE),
    ),
    "replicas_unavailable": Guide(
        (
            "Read the events and the waiting reason of the pods that are not ready.",
            "Read the logs of the newest pod that fails.",
            "If this followed a rollout, roll back and fix the new version afterwards.",
        ),
        "Use a rolling update with maxUnavailable 0, so that a bad version never replaces working replicas.",
        "Ready replicas equal desired replicas and stay so for a full scan window.",
        (_DESCRIBE, _PREVIOUS, _ROLLOUT),
    ),
    "scheduling_failed": Guide(
        (
            "Read the event text. It names the missing resource, taint or volume.",
            "Lower requests that are far above real use, or add a node.",
            "Check node selectors, affinity rules and taints if capacity is available.",
        ),
        "Review requests from measured use, so that reserved but unused capacity does not block new pods.",
        "All pods are scheduled and no new FailedScheduling event appears.",
        (_EVENTS, "kubectl describe nodes"),
    ),
    "probe_failures": Guide(
        (
            "Check what the probe endpoint answered at these times, and how long it took.",
            "If the service was only slow, raise the probe timeout or give it more CPU.",
            "Use a startup probe for services that need long to start.",
        ),
        "Keep the liveness check free of dependencies, so that a slow database does not restart every replica.",
        "No new probe failures during a scan window under normal load.",
        (_DESCRIBE, _EVENTS),
    ),
    "volume_mount_failed": Guide(
        (
            "Read the event text. It names the volume and the reason.",
            "Check that the claim, secret or config map exists in the same namespace.",
            "Check the storage driver, and whether another node still holds the volume.",
        ),
        "Use a StatefulSet for workloads with their own volume, so that moves between nodes stay orderly.",
        "The pod starts and no new FailedMount event appears.",
        (_EVENTS, "kubectl get pvc -n {namespace}"),
    ),
    "volume_not_bound": Guide(
        (
            "Read the events of the claim for the reason.",
            "Check that its storage class exists and can provide the size and access mode.",
            "Create a matching volume if the class does not provision by itself.",
        ),
        "Set a default storage class and quotas, so that claims fail early with a clear reason.",
        "The claim reports the phase Bound.",
        ("kubectl get pvc,storageclass -n {namespace}", _EVENTS),
    ),
    "frequent_restarts": Guide(
        (
            "Read the logs of the previous container instance and its exit reason.",
            "Separate crashes from restarts by the liveness probe. The events show which one it was.",
            "Fix the first error, or relax a probe that is stricter than the service can meet under load.",
        ),
        "Handle temporary dependency failures inside the service instead of exiting.",
        "The restart count stops rising.",
        (_PREVIOUS, _DESCRIBE),
    ),
    "single_instance": Guide(
        (
            "Check whether the service can run more than once: no local state, no exclusive locks.",
            "Run at least two replicas, on different nodes.",
            "If it must stay single, write down the accepted downtime and test how fast it recovers.",
        ),
        "Add a pod disruption budget, so that maintenance never removes every replica at once.",
        "Two or more replicas are ready, and callers keep working while one is stopped.",
        (_PODS,),
        _two_replicas,
    ),
    "replicas_colocated": Guide(
        (
            "Add a topology spread constraint to the pod template.",
            "Roll out the change, because it applies to new pods only.",
        ),
        "Spread over zones as well if the cluster has several.",
        "The replicas run on at least two nodes.",
        (_PODS,),
        _spread,
    ),
    "autoscaler_at_max": Guide(
        (
            "Check that the nodes have room for more replicas.",
            "Raise the maximum, or reduce the work that each request needs.",
        ),
        "Set an alert for the time spent at the maximum, and review the limit after traffic changes.",
        "The autoscaler stays below its maximum at peak load.",
        ("kubectl get hpa -n {namespace}",),
    ),
    "no_autoscaling_under_load": Guide(
        (
            "Check that the service can run with a changing number of replicas.",
            "Add an autoscaler with a CPU target around 70%.",
            "Set the minimum to survive the loss of one replica, and the maximum to what the nodes can hold.",
        ),
        "Scale on requests or queue depth if CPU does not follow the load.",
        "Replicas rise under load, and CPU use stays near the target.",
        ("kubectl get hpa -n {namespace}", "kubectl top pods -n {namespace}"),
        _autoscaler,
    ),
    # --- Configuration ---
    "missing_limits": Guide(
        (
            "Measure normal and peak use of CPU and memory for each container.",
            "Set requests near normal use, and limits above the peak.",
            "Review the values after a week of real traffic.",
        ),
        "Add a LimitRange to the namespace, so that new workloads get defaults.",
        "Every container has requests and limits, without throttling or OOMKilled terminations.",
        ("kubectl top pods -n {namespace} --containers",),
        _limits,
    ),
    "missing_probes": Guide(
        (
            "Add a readiness check that fails while the service cannot serve traffic.",
            "Add a liveness check that fails only when a restart would help.",
        ),
        "Add a startup probe if the service needs more than a few seconds to start.",
        "Both checks exist, and a rollout does not send traffic to pods that are not ready.",
        (_DESCRIBE,),
        _probes,
    ),
    "mutable_image_tag": Guide(
        (
            "Find out which version runs now, and pin its version tag or digest.",
            "Let the build pipeline update the tag with every release.",
        ),
        "Pin by digest, so that a rollback always returns to the same image.",
        "Every image reference has a version tag or digest.",
        ("kubectl get pods -n {namespace} -o jsonpath='{{..imageID}}'",),
    ),
    "configuration_drift": Guide(
        (
            "Decide for each difference whether the blueprint or the running system is right.",
            "Update the blueprint, or deploy it again.",
            "Find out how the change was made, so that the next one goes through the blueprint.",
        ),
        "Deploy from version control only. A tool that compares both continuously finds drift within minutes.",
        "A new scan with the same blueprint reports no difference.",
        ("kubectl get {kind}/{name} -n {namespace} -o yaml",),
    ),
    "declared_workload_missing": Guide(
        (
            "Check whether it was removed on purpose, was never deployed, or runs in another namespace.",
            "Deploy it, or remove it from the blueprint.",
        ),
        "Deploy all manifests of a system together, so that parts cannot be forgotten.",
        "The workload is found in the next scan, or the blueprint no longer lists it.",
    ),
    # --- Logs ---
    "log_application_error": Guide(
        (
            "Start with the most frequent message and find its first occurrence.",
            "Link it to a request, a release or a dependency at that time.",
            "Fix the cause, or lower the level if the message needs no action.",
        ),
        "Log a request ID with every error, so that one failure can be followed through all services.",
        "The message no longer appears, or appears below the threshold.",
        (_LOGS,),
    ),
    "log_timeout": Guide(
        (
            "Find which call timed out, and check latency and load of the called service.",
            "Compare the timeout with the normal duration of the call.",
            "Fix the slow dependency before raising the timeout.",
        ),
        "Give the whole request one deadline, and pass on what is left of it with every call.",
        "The timeout messages stop under the same traffic.",
        (_LOGS,),
    ),
    "log_dependency_failure": Guide(
        (
            "Check the health of the named dependency at the time of the first message.",
            "Check address, credentials and network policy if the dependency was healthy.",
            "Add retries with backoff for calls that are safe to repeat.",
        ),
        "Define what the service does without this dependency, such as serving a cached or reduced answer.",
        "The service reaches the dependency for a full scan window.",
        (_LOGS, _PODS),
    ),
    "log_resource_exhaustion": Guide(
        (
            "Find which resource the message names: memory, queue, connections, files or disk.",
            "Compare its use with its limit in the same window.",
            "Raise the limit if use is legitimate, otherwise reduce demand or release the resource earlier.",
        ),
        "Export the use of this resource as a metric, so that the next scan sees it before it runs out.",
        "The message no longer appears at the same load.",
        (_LOGS, _DESCRIBE),
    ),
    "log_crash": Guide(
        (
            "Collect the stack trace of the first crash in the window.",
            "Check whether it started with a release, and roll back if so.",
            "Fix that error and add a test for it.",
        ),
        "Handle the error at the edge of a request, so that one bad input cannot stop the whole process.",
        "No crash messages and no new restarts.",
        (_PREVIOUS, _ROLLOUT),
    ),
    "log_deployment_failure": Guide(
        (
            "Check image name, tag and registry access.",
            "Check the output of migrations and start-up configuration.",
            "Roll back to the last working version if users are affected.",
        ),
        "Test the image and its migrations in a staging environment before the rollout.",
        "The rollout completes and all replicas run the intended version.",
        (_ROLLOUT, _EVENTS),
    ),
    # --- LLM inference ---
    "ttft_above_objective": Guide(
        (
            "Check the queue. If requests wait, add replicas or raise the number that run together.",
            "Check prompt length, because long prompts take longer before the first token.",
            "Turn on prefix caching if many prompts start with the same text.",
        ),
        "Route requests that share a prefix to the same replica, so that its cache is used.",
        "p95 time to first token stays below the objective at the same request rate.",
        (_LOGS,),
        _more_replicas,
    ),
    "token_throughput_drop": Guide(
        (
            "Check whether CPU, GPU or memory became scarce when the rate fell.",
            "Compare batch size and request length before and after.",
            "Check for a change of model, precision or server settings.",
        ),
        "Use continuous batching and a smaller or quantized model if quality allows it.",
        "Token rate returns to its earlier level and the queue drains.",
        (_LOGS,),
    ),
    "gpu_memory_high": Guide(
        (
            "Check whether the server reserves GPU memory in advance, which is normal for some servers.",
            "If it does not, reduce context length, batch size or concurrency.",
        ),
        "Use a quantized model or a smaller key-value cache to make room for more requests.",
        "No out-of-memory errors at peak load.",
        (_LOGS,),
    ),
    "gpu_underused_with_queue": Guide(
        (
            "Raise the maximum batch size or the number of parallel requests.",
            "Check for a CPU-side bottleneck, such as tokenization or data loading.",
        ),
        "Turn on continuous batching, so that new requests join a running batch.",
        "GPU use rises and the queue drains at the same request rate.",
        (_LOGS,),
    ),
    # --- Streaming ---
    "startup_delay_high": Guide(
        (
            "Measure manifest and first-segment delivery separately.",
            "Start with a lower bitrate and shorter first segments.",
            "Check that both are served from the cache.",
        ),
        "Preload the first segments of popular titles at the edge.",
        "p95 start-up delay stays below the objective.",
    ),
    "segment_latency_high": Guide(
        (
            "Compare delivery time with segment length. Playback stalls when delivery takes longer.",
            "Check cache hit ratio and origin load.",
        ),
        "Raise the cache lifetime of segments, which never change after they are published.",
        "p95 delivery time stays well below the segment length.",
    ),
    "rebuffering_high": Guide(
        (
            "Compare segment delivery time with segment length in the same window.",
            "Find out whether one region, network or title is affected.",
            "Add a lower bitrate for viewers on slow connections.",
        ),
        "Tune the player to change bitrate earlier and to keep a longer buffer.",
        "The rebuffering ratio stays below its threshold at the same audience size.",
    ),
    "playback_errors_high": Guide(
        (
            "Group failures by player version, title and region.",
            "Check manifests, licences and encryption keys of the affected group.",
        ),
        "Test playback of new titles automatically before they are published.",
        "The playback error ratio stays below its threshold.",
    ),
    # --- Data processing ---
    "consumer_lag_growing": Guide(
        (
            "Compare the rate of new messages with the processing rate.",
            "Add consumers, up to the number of partitions.",
            "Shorten the work per message, for example with batched writes.",
        ),
        "Scale consumers on lag, and add partitions before the next growth step.",
        "Lag falls or stays constant under the same message rate.",
        (_LOGS,),
    ),
    "jobs_failing": Guide(
        (
            "Read the logs of the latest failed job.",
            "Fix the cause, then run the job again.",
            "Check that a second run cannot process the same data twice.",
        ),
        "Limit retries and set a deadline, so that a broken job does not use resources for hours.",
        "The next run completes, and the number of failed jobs stops rising.",
        ("kubectl get jobs -n {namespace}", _EVENTS),
    ),
}

# Rules that share one guide, or carry a name in their code.
_ALIASES = {
    "node_cpu_requests_high": "node_requests_high",
    "node_memory_requests_high": "node_requests_high",
    "network_transmit_saturated": "network_saturated",
    "network_receive_saturated": "network_saturated",
}


def guide_for(issue: str) -> Guide | None:
    if issue.startswith("upstream_latency_high_"):
        return GUIDES["upstream_latency_high"]
    return GUIDES.get(_ALIASES.get(issue, issue))


def remediation_for(finding: Finding, ctx: AgentContext) -> Remediation:
    guide = guide_for(finding.issue)
    if (
        guide is None
    ):  # A rule without a guide still gets an answer. A test keeps this from happening unnoticed.
        return Remediation(
            steps=[finding.recommended_action], verify="A new scan no longer reports this finding."
        )
    name = finding.component
    safe = bool(_SAFE_NAME.fullmatch(name))
    workload = next((w for w in ctx.of_kind("workload") if w.component == name), None) if safe else None
    values: dict[str, str] | None = None
    if workload:
        values = {
            "name": name,
            "namespace": workload.data["namespace"],
            "kind": workload.data["kind"].lower(),
        }
    elif (
        safe
        and finding.resource.startswith("node/")
        and any(n.component == name for n in ctx.of_kind("node"))
    ):
        values = {"name": name}
    elif "kubernetes" in ctx.sources and safe and finding.resource.count("/") == 1:
        namespace = finding.resource.split("/")[0]  # Resources in a namespace, such as a volume claim.
        values = {"namespace": namespace} if _SAFE_NAME.fullmatch(namespace) and namespace != "node" else None
    commands = []
    for template in guide.commands if values else ():
        try:
            commands.append(template.format(**(values or {})))
        except KeyError:  # Needs more than is known about this resource.
            continue
    example: str | None = None
    notes: list[str] = []
    if guide.example and workload:
        written = guide.example(Target(name=name, workload=workload, ctx=ctx))
        if written:
            example, notes = written
    return Remediation(
        steps=list(guide.steps),
        example=example,
        example_notes=notes,
        commands=commands,
        optimization=guide.optimization,
        verify=guide.verify,
    )
