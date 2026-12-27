from __future__ import annotations

from datetime import timedelta

from app.agents.base import Agent, AgentContext, describe_findings, fmt, lower, make_finding
from app.connectors.logs import parse_timestamp
from app.models.domain import AgentName, AgentOutput, Category, EvidenceItem, Finding, Priority

_LIMITS = {"cpu_limit": ("CPU limit", "cores"), "memory_limit": ("memory limit", "bytes")}
_CHECKS = {"readiness_probe": "readiness check", "liveness_probe": "liveness check"}
_EVENTS: dict[str, tuple[str, Category, Priority, str, str, str]] = {
    # reason: issue, category, priority, title, impact, action
    "FailedScheduling": (
        "scheduling_failed",
        Category.CAPACITY,
        Priority.HIGH,
        "Pods of {name} could not be scheduled",
        "The workload runs with fewer replicas than intended, or not at all.",
        "Compare the pod's requests and placement rules with free node capacity, then lower the requests or add capacity.",
    ),
    "Unhealthy": (
        "probe_failures",
        Category.RELIABILITY,
        Priority.MEDIUM,
        "Health checks failed on {name}",
        "Instances that fail readiness stop receiving traffic, and failed liveness checks cause restarts.",
        "Check what the probe endpoint reported at these times, and confirm the probe timeout suits the workload's latency.",
    ),
    "FailedMount": (
        "volume_mount_failed",
        Category.RELIABILITY,
        Priority.HIGH,
        "A volume could not be mounted for {name}",
        "The pod cannot start until the volume is available.",
        "Check that the volume claim, secret or config map exists and that the storage driver is healthy.",
    ),
}


class KubernetesAgent(Agent):
    name = AgentName.KUBERNETES
    title = "Kubernetes Operations Agent"
    focus = "workload health, scheduling, restarts and differences between declared and running state"

    def applies(self, ctx: AgentContext) -> str | None:
        return None if "kubernetes" in ctx.sources else "No Kubernetes data was collected."

    def analyze(self, ctx: AgentContext) -> AgentOutput:
        findings: list[Finding] = []
        workloads = ctx.of_kind("workload")
        for item in workloads:
            findings += self._workload(ctx, item)
        for event in ctx.of_kind("warning_event"):
            if event.data.get("transient_count", 0) >= event.data["count"]:
                continue  # Probes that failed only during a normal start or rollout.
            if spec := _EVENTS.get(event.data["reason"]):
                issue, category, priority, title, impact, action = spec
                findings.append(
                    make_finding(
                        self.name,
                        issue,
                        category,
                        priority,
                        event.resource,
                        [event],
                        title=title.format(name=event.component),
                        description=f"Kubernetes recorded {event.data['count']} {event.data['reason']} "
                        f"event{'' if event.data['count'] == 1 else 's'} for "
                        f"{event.component} in the scan window.",
                        impact=impact,
                        action=action,
                        confidence=0.9,
                        facts=[f"Latest message: {event.data['message']}"],
                    )
                )
        for node in ctx.of_kind("node"):
            findings += self._node(node)
        for claim in ctx.of_kind("volume_claim"):
            if claim.data["phase"] != "Bound":
                findings.append(
                    make_finding(
                        self.name,
                        "volume_not_bound",
                        Category.RELIABILITY,
                        Priority.HIGH,
                        claim.resource,
                        [claim],
                        title=f"Volume claim {claim.component} is {str(claim.data['phase']).lower()}",
                        description=f"The volume claim {claim.component} has no storage attached.",
                        impact="Pods that need this volume cannot start.",
                        action="Check that the storage class exists and can provision the requested size.",
                        facts=[f"Claim phase: {claim.data['phase']}."],
                        confidence=0.95,
                    )
                )
        findings += self._drift(ctx, workloads)
        ready = sum(w.data["ready"] >= w.data["desired"] for w in workloads)
        return AgentOutput(
            agent=self.name,
            summary=describe_findings(
                findings, f"All {len(workloads)} workloads have their desired replicas ready."
            ),
            findings=findings,
            missing_data=[] if workloads else ["No workloads were found in the configured namespaces."],
            highlights={
                "workloads": len(workloads),
                "workloads_ready": ready,
                "nodes": len(ctx.of_kind("node")),
                "restarts": sum(w.data["restarts"] for w in workloads),
                "warning_events": sum(int(e.data["count"]) for e in ctx.of_kind("warning_event")),
            },
        )

    def _workload(self, ctx: AgentContext, item: EvidenceItem) -> list[Finding]:
        data, name = item.data, item.component
        desired, ready = data["desired"], data["ready"]
        findings = []
        if desired > ready:
            waiting = ", ".join(f"{r} ({n})" for r, n in data["waiting_reasons"].items())
            facts = [f"Desired replicas: {desired}. Ready replicas: {ready}."]
            if waiting:
                facts.append(f"Containers are waiting: {waiting}.")
            down = ready == 0
            findings.append(
                make_finding(
                    self.name,
                    "replicas_unavailable",
                    Category.AVAILABILITY,
                    Priority.CRITICAL
                    if down
                    else Priority.HIGH
                    if ready / desired <= 0.5
                    else Priority.MEDIUM,
                    item.resource,
                    [item],
                    title=f"{name} has {'no ready replicas' if down else f'{ready} of {desired} replicas ready'}",
                    description=f"{data['kind']} {name} wants {desired} replicas and has {ready} ready.",
                    impact="The workload cannot serve any request."
                    if down
                    else "The remaining replicas carry all traffic, with less room for another failure.",
                    action="Look at the events and logs of the pods that are not ready, and roll back if this followed a rollout.",
                    facts=facts,
                    confidence=0.95,
                    limitations=["This is the state when the scan ran, not over the whole window."],
                )
            )
        priority = ctx.policy.restarts.classify(data["restarts"])
        oom = data["termination_reasons"].get("OOMKilled", 0)
        last = (
            parse_timestamp(data["last_termination"], ctx.scope.start) if data["last_termination"] else None
        )
        recent = last is not None and last >= ctx.scope.start - timedelta(minutes=1)
        if oom:
            findings.append(
                make_finding(
                    self.name,
                    "oom_killed",
                    Category.CAPACITY,
                    Priority.HIGH if recent else Priority.MEDIUM,
                    item.resource,
                    [item],
                    title=f"{name} was stopped for exceeding its memory limit",
                    description=f"The most recent terminations of {name} include {oom} with reason OOMKilled.",
                    impact="Requests in progress are lost each time, and the workload may restart repeatedly.",
                    action="Compare memory usage with the limit. Raise the limit if usage is legitimate, otherwise look for a leak.",
                    facts=[
                        f"Terminations with reason OOMKilled: {oom}.",
                        f"Last termination: {data['last_termination']}.",
                    ],
                    confidence=0.95,
                )
            )
        elif priority:
            findings.append(
                make_finding(
                    self.name,
                    "frequent_restarts",
                    Category.RELIABILITY,
                    priority if recent else lower(priority),
                    item.resource,
                    [item],
                    title=f"{name} has restarted {data['restarts']} times",
                    description=f"Containers of {name} have restarted {data['restarts']} times since their pods were created.",
                    impact="Each restart drops work in progress and lowers capacity for a time.",
                    action="Read the logs from the previous container instance and check exit reasons and liveness settings.",
                    facts=[
                        f"Total restarts: {data['restarts']}.",
                        f"Termination reasons: {', '.join(data['termination_reasons']) or 'not recorded'}.",
                    ],
                    limitations=["Restart counts cover the life of each pod, not only the scan window."],
                    confidence=0.85,
                )
            )
        return findings

    def _node(self, item: EvidenceItem) -> list[Finding]:
        conditions, name = item.data["conditions"], item.component
        findings = []
        if conditions.get("Ready") != "True":
            findings.append(
                make_finding(
                    self.name,
                    "node_not_ready",
                    Category.AVAILABILITY,
                    Priority.HIGH,
                    item.resource,
                    [item],
                    title=f"Node {name} is not ready",
                    description=f"The Ready condition of node {name} is {conditions.get('Ready', 'missing')}.",
                    impact="Pods on this node may be unreachable, and new pods will not be placed on it.",
                    action="Check the kubelet, network and disk of the node.",
                    facts=[f"Ready condition: {conditions.get('Ready', 'missing')}."],
                    confidence=0.95,
                )
            )
        pressure = [
            c for c in ("MemoryPressure", "DiskPressure", "PIDPressure") if conditions.get(c) == "True"
        ]
        if pressure:
            findings.append(
                make_finding(
                    self.name,
                    "node_pressure",
                    Category.CAPACITY,
                    Priority.HIGH,
                    item.resource,
                    [item],
                    title=f"Node {name} reports resource pressure",
                    description=f"Node {name} reports {', '.join(pressure)}.",
                    impact="Kubernetes may evict pods from this node.",
                    action="Find what uses the resource and move or limit it.",
                    facts=[f"Active conditions: {', '.join(pressure)}."],
                    confidence=0.95,
                )
            )
        return findings

    def _drift(self, ctx: AgentContext, workloads: list[EvidenceItem]) -> list[Finding]:
        """Compare what the blueprint declares with what is running."""
        running = {w.component: w for w in workloads}
        namespaces = {w.data["namespace"] for w in workloads}
        scalers = {h.component: h for h in ctx.of_kind("hpa")}
        by_ref = {e.ref: e for e in ctx.evidence}
        findings = []
        for declared in ctx.blueprint.workloads():
            evidence = by_ref.get(declared.evidence_ref or "")
            if evidence is None or declared.kind not in ("Deployment", "StatefulSet", "DaemonSet"):
                continue
            if declared.namespace and declared.namespace not in namespaces:
                continue  # Outside the collected scope, so its absence means nothing.
            actual = running.get(declared.name)
            if actual is None:
                findings.append(
                    make_finding(
                        self.name,
                        "declared_workload_missing",
                        Category.CONFIGURATION,
                        Priority.MEDIUM,
                        declared.name,
                        [evidence],
                        title=f"{declared.name} is declared but not running",
                        description=f"{declared.source} declares {declared.kind} {declared.name}, which was not found in the "
                        "collected namespaces.",
                        impact="Anything that depends on it may fail, or the blueprint is out of date.",
                        action="Deploy the workload or remove it from the blueprint.",
                        facts=[f"Declared in {declared.source}."],
                        confidence=0.8,
                        limitations=["Only the configured namespaces were searched."],
                    )
                )
                continue
            differences = []
            scaler = scalers.get(declared.name)
            wanted = actual.data["desired"]
            if declared.replicas is not None and declared.replicas != wanted:
                in_range = scaler and scaler.data["min"] <= wanted <= (scaler.data["max"] or wanted)
                if not in_range:
                    differences.append(
                        f"replicas: declared {declared.replicas}, running configuration {wanted}"
                    )
            containers = {c["name"]: c for c in actual.data["containers"]}
            for container in declared.containers:
                live = containers.get(container.name)
                if live is None:
                    continue
                image = live["image"]
                if container.image and image and container.image != image:
                    differences.append(
                        f"image of {container.name}: declared {container.image}, running {image}"
                    )
                for key, (label, unit) in _LIMITS.items():
                    before, now = getattr(container, key), live[key]
                    if before != now:
                        differences.append(
                            f"{label} of {container.name}: declared {fmt(before, unit) if before else 'none'}, "
                            f"running {fmt(now, unit) if now else 'none'}"
                        )
                for key, label in _CHECKS.items():
                    declares = getattr(container, key)
                    if declares is not None and declares != live[key]:
                        differences.append(
                            f"{label} of {container.name}: "
                            + ("declared, but not running" if declares else "running, but not declared")
                        )
            if differences:
                findings.append(
                    make_finding(
                        self.name,
                        "configuration_drift",
                        Category.CONFIGURATION,
                        Priority.LOW,
                        actual.resource,
                        [evidence, actual],
                        title=f"{declared.name} differs from its blueprint",
                        description=f"The running configuration of {declared.name} does not match {declared.source}.",
                        impact="The next deployment from the blueprint would change the running system in ways nobody planned.",
                        action="Decide which side is correct, then update the blueprint or redeploy.",
                        facts=[f"Difference in {d}." for d in differences],
                        confidence=0.9,
                    )
                )
        return findings
