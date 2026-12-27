from __future__ import annotations

from app.agents.base import (
    Agent,
    AgentContext,
    describe_findings,
    fmt,
    make_finding,
    series_confidence,
    stat,
    threshold_finding,
)
from app.agents.blueprint import limits_finding, probes_finding
from app.models.domain import AgentName, AgentOutput, Category, Finding, Priority


class ReliabilityAgent(Agent):
    name = AgentName.RELIABILITY
    title = "Reliability and Capacity Agent"
    focus = "headroom, single points of failure, scaling behavior and capacity trends"

    def applies(self, ctx: AgentContext) -> str | None:
        if ctx.of_kind("workload") or ctx.of_kind("timeseries"):
            return None
        return "No runtime data was collected."

    def analyze(self, ctx: AgentContext) -> AgentOutput:
        findings: list[Finding | None] = [
            *self._instances(ctx),
            *self._settings(ctx),
            *self._scaling(ctx),
            *self._queues(ctx),
            *self._memory_growth(ctx),
            *self._nodes(ctx),
        ]
        found = [f for f in findings if f]
        headroom: dict[str, dict[str, float]] = {}
        for metric in ("cpu_saturation", "memory_saturation"):
            for item in ctx.series(metric):
                headroom.setdefault(item.component, {})[metric.split("_")[0]] = round(
                    1 - stat(item, "recent_avg"), 4
                )
        missing = []
        if not headroom:
            missing.append(
                "Resource headroom: usage relative to limits is not available from the connected sources."
            )
        if not ctx.of_kind("hpa") and "kubernetes" not in ctx.sources:
            missing.append("Scaling behavior: no Kubernetes connection, so autoscaler state is unknown.")
        return AgentOutput(
            agent=self.name,
            summary=describe_findings(
                found, "No reliability or capacity risks were found in the collected data."
            ),
            findings=found,
            missing_data=missing,
            highlights={"headroom": headroom},
        )

    def _instances(self, ctx: AgentContext) -> list[Finding]:
        findings = []
        workloads = ctx.of_kind("workload")
        node_count = len(ctx.of_kind("node"))
        singles = [(w, w.data["desired"]) for w in workloads if w.data["kind"] != "DaemonSet"]
        seen = {w.component for w in workloads}
        singles += [(t, int(stat(t, "last"))) for t in ctx.series("targets_total") if t.component not in seen]
        for item, count in singles:
            dependents = ctx.dependents_of(item.component)
            if count == 1 and dependents:
                findings.append(
                    make_finding(
                        self.name,
                        "single_instance",
                        Category.AVAILABILITY,
                        Priority.MEDIUM,
                        item.resource,
                        [item],
                        title=f"{item.component} is a single instance that others depend on",
                        description=f"One instance of {item.component} is running, and {', '.join(dependents)} "
                        f"depend{'s' if len(dependents) == 1 else ''} on it.",
                        impact="A restart or node failure interrupts every dependent service until the instance returns.",
                        action=f"Run at least two replicas of {item.component}, or document the accepted downtime if it cannot "
                        "be replicated.",
                        facts=["Running instances: 1.", f"Declared dependents: {', '.join(dependents)}."],
                        confidence=0.9,
                    )
                )
        for item in workloads:
            if node_count > 1 and item.data["ready"] > 1 and len(item.data["nodes"]) == 1:
                findings.append(
                    make_finding(
                        self.name,
                        "replicas_colocated",
                        Category.AVAILABILITY,
                        Priority.MEDIUM,
                        item.resource,
                        [item],
                        title=f"All replicas of {item.component} run on one node",
                        description=f"{item.data['ready']} replicas of {item.component} share node {item.data['nodes'][0]}.",
                        impact="Losing that node takes down every replica at once.",
                        action="Add a topology spread constraint or pod anti-affinity rule.",
                        facts=[f"Nodes in the cluster: {node_count}. Nodes used: 1."],
                        confidence=0.95,
                    )
                )
        return findings

    def _settings(self, ctx: AgentContext) -> list[Finding]:
        findings = []
        for item in ctx.of_kind("workload"):
            containers = item.data["containers"]
            limits = [c["name"] for c in containers if c["cpu_limit"] is None or c["memory_limit"] is None]
            probes = [c["name"] for c in containers if not (c["readiness_probe"] and c["liveness_probe"])]
            if limits:
                findings.append(limits_finding(self.name, item.resource, limits, [item], "runs with"))
            if probes:
                findings.append(probes_finding(self.name, item.resource, probes, [item], "runs with"))
        for finding in findings:
            finding.title = finding.title.replace(finding.resource, finding.component)
            finding.description = finding.description.replace(finding.resource, finding.component)
        return findings

    def _scaling(self, ctx: AgentContext) -> list[Finding]:
        findings = []
        scalers = {h.component: h for h in ctx.of_kind("hpa")}
        for name, item in scalers.items():
            data = item.data
            if data["max"] and data["current"] >= data["max"] > data["min"]:
                findings.append(
                    make_finding(
                        self.name,
                        "autoscaler_at_max",
                        Category.CAPACITY,
                        Priority.MEDIUM,
                        item.resource,
                        [item],
                        title=f"The autoscaler for {name} is at its maximum",
                        description=f"{name} runs {data['current']} replicas, which is the configured maximum.",
                        impact="Further load cannot be absorbed by adding replicas.",
                        action="Raise the maximum if nodes have room, or reduce the work each request needs.",
                        facts=[f"Current: {data['current']}. Maximum: {data['max']}."],
                        confidence=0.95,
                    )
                )
        for workload in ctx.of_kind("workload"):
            name = workload.component
            cpu = ctx.series_for("cpu_saturation", name)
            if (
                cpu
                and name not in scalers
                and ctx.policy.saturation.classify(stat(cpu, "recent_avg")) == Priority.HIGH
            ):
                findings.append(
                    make_finding(
                        self.name,
                        "no_autoscaling_under_load",
                        Category.CAPACITY,
                        Priority.MEDIUM,
                        workload.resource,
                        [workload, cpu],
                        title=f"{name} is near its CPU limit and has no autoscaler",
                        description=f"{name} averaged {fmt(stat(cpu, 'recent_avg'), 'ratio')} of its CPU limit, and no "
                        "autoscaler targets it.",
                        impact="Someone has to add replicas by hand when load grows.",
                        action="Add a horizontal pod autoscaler with a CPU target around 70%.",
                        facts=["No autoscaler targets this workload."],
                        confidence=series_confidence(cpu),
                    )
                )
        return findings

    def _queues(self, ctx: AgentContext) -> list[Finding | None]:
        band = ctx.policy.queue_depth
        return [
            threshold_finding(
                ctx,
                self.name,
                item,
                band.classify(stat(item, "recent_avg")),
                band.medium,
                issue="queue_backlog",
                category=Category.CAPACITY,
                label="Request backlog",
                impact="Requests wait before any work starts, which adds directly to response time.",
                action="Add workers or replicas, shorten the work per request, or shed load once the queue passes a set length.",
                inferences=["A lasting queue suggests requests arrive faster than they are completed."],
            )
            for item in ctx.series("queue_depth")
        ]

    def _memory_growth(self, ctx: AgentContext) -> list[Finding]:
        """Straight-line projection of memory use, always presented as an estimate."""
        findings = []
        for item in ctx.series("memory_saturation"):
            early, recent = stat(item, "early_avg"), stat(item, "recent_avg")
            if item.window_start is None or item.window_end is None or stat(item, "samples") < 12:
                continue
            # The two averages are centred two thirds of the window apart.
            minutes = (item.window_end - item.window_start).total_seconds() / 60 * 2 / 3
            slope = (recent - early) / minutes if minutes else 0
            if recent < 0.5 or recent >= ctx.policy.saturation.medium or slope <= 0:
                continue
            remaining = (1 - recent) / slope
            if remaining <= 60:
                findings.append(
                    make_finding(
                        self.name,
                        "memory_growth",
                        Category.CAPACITY,
                        Priority.MEDIUM,
                        item.resource,
                        [item],
                        title=f"Memory use is growing on {item.component}",
                        description=f"Memory on {item.component} went from {fmt(early, 'ratio')} to {fmt(recent, 'ratio')} of "
                        "its limit within the window.",
                        impact="The process is stopped if it reaches the limit.",
                        action="Check for unbounded caches or a leak before raising the limit.",
                        facts=[
                            f"Early average: {fmt(early, 'ratio')}. Recent average: {fmt(recent, 'ratio')}."
                        ],
                        inferences=[
                            f"Estimate: at this rate the limit would be reached in about {remaining:.0f} minutes."
                        ],
                        limitations=[
                            "The estimate assumes steady growth, which short windows cannot confirm."
                        ],
                        confidence=0.55,
                    )
                )
        return findings

    def _nodes(self, ctx: AgentContext) -> list[Finding]:
        findings = []
        for item in ctx.of_kind("node"):
            for resource in ("cpu", "memory"):
                total = item.data[f"allocatable_{resource}"]
                if not total:
                    continue
                ratio = item.data[f"requested_{resource}"] / total
                if priority := ctx.policy.node_request_ratio.classify(ratio):
                    findings.append(
                        make_finding(
                            self.name,
                            f"node_{resource}_requests_high",
                            Category.CAPACITY,
                            priority,
                            item.resource,
                            [item],
                            title=f"{resource.capitalize() if resource == 'memory' else 'CPU'} on node {item.component} is almost fully reserved",
                            description=f"Pods in the collected namespaces request {ratio * 100:.0f}% of the allocatable "
                            f"{'CPU' if resource == 'cpu' else 'memory'}.",
                            impact="New or rescheduled pods may not fit.",
                            action="Compare requests with real usage and lower inflated ones, or add a node.",
                            facts=[f"Reserved share: {ratio * 100:.0f}%."],
                            limitations=[f"Counts only pods in: {', '.join(item.data['requests_scope'])}."],
                            confidence=0.9,
                        )
                    )
        return findings
