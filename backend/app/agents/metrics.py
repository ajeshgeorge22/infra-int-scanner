from __future__ import annotations

from app.agents.base import (
    Agent,
    AgentContext,
    describe_findings,
    make_finding,
    series_confidence,
    stat,
    threshold_finding,
    trend,
)
from app.connectors.metric_catalog import BY_KEY
from app.models.domain import AgentName, AgentOutput, Category, Finding, Priority

_SATURATION = {
    "cpu_saturation": (
        "cpu_saturated",
        "High CPU use against its limit",
        "The process is throttled near its limit, which raises latency and can delay health checks.",
        "Profile the hot path first. If the work is legitimate, raise the CPU limit or add replicas.",
    ),
    "memory_saturation": (
        "memory_near_limit",
        "High memory use against its limit",
        "Reaching the limit stops the process and loses its work in progress.",
        "Check whether memory grows without bound. If usage is steady and legitimate, raise the limit.",
    ),
}
_NODE = {
    "node_cpu_utilization": (
        "node_cpu_high",
        "High CPU use",
        "Every workload on the node competes for CPU time.",
    ),
    "node_memory_utilization": (
        "node_memory_high",
        "High memory use",
        "The operating system may stop processes to free memory.",
    ),
    "node_disk_utilization": (
        "node_disk_high",
        "High disk use",
        "A full disk stops logging, databases and image pulls.",
    ),
}


class MetricsAgent(Agent):
    name = AgentName.METRICS
    title = "Metrics Analysis Agent"
    focus = "latency, errors, throughput and resource saturation"

    def applies(self, ctx: AgentContext) -> str | None:
        return None if ctx.of_kind("timeseries") else "No metrics were collected."

    def analyze(self, ctx: AgentContext) -> AgentOutput:
        policy = ctx.policy
        findings: list[Finding | None] = []
        for item in ctx.series("error_ratio"):
            findings.append(
                threshold_finding(
                    ctx,
                    self.name,
                    item,
                    policy.error_ratio.classify(stat(item, "recent_avg")),
                    policy.error_ratio.medium,
                    issue="error_ratio_high",
                    category=Category.RELIABILITY,
                    label="Elevated error ratio",
                    impact="This share of requests failed with a server error.",
                    action="Group the errors by endpoint and by dependency, starting with the time they began.",
                )
            )
        for item in ctx.series("latency_p95"):
            objective = policy.latency_objective_by_component.get(
                item.component, policy.latency_p95_objective
            )
            finding = threshold_finding(
                ctx,
                self.name,
                item,
                policy.latency_priority(stat(item, "recent_avg"), objective),
                objective,
                issue="latency_above_objective",
                category=Category.PERFORMANCE,
                label="Slow responses (p95)",
                threshold_name="objective",
                impact="One in twenty requests takes at least this long, and callers may time out.",
                action="Compare with CPU, queue depth and dependency latency over the same period to find where time is spent.",
            )
            findings.append(finding)
            change = trend(item)
            if (
                finding is None
                and change
                and change >= policy.trend_ratio
                and stat(item, "recent_avg") >= objective / 4
            ):
                findings.append(
                    make_finding(
                        self.name,
                        "latency_rising",
                        Category.PERFORMANCE,
                        Priority.LOW,
                        item.resource,
                        [item],
                        title=f"Latency is rising on {item.component}",
                        description=f"p95 latency on {item.component} rose to {change:.1f} times its early-window average "
                        "and is still within the objective.",
                        impact="If the rise continues, the latency objective will be missed.",
                        action="Scan again over a longer window to see whether the rise is a trend or normal variation.",
                        facts=[f"The late-window average was {change:.1f} times the early-window average."],
                        confidence=min(0.7, series_confidence(item)),
                    )
                )
        for metric, (issue, label, impact, action) in _SATURATION.items():
            for item in ctx.series(metric):
                findings.append(
                    threshold_finding(
                        ctx,
                        self.name,
                        item,
                        policy.saturation.classify(stat(item, "recent_avg")),
                        policy.saturation.medium,
                        issue=issue,
                        category=Category.CAPACITY,
                        label=label,
                        impact=impact,
                        action=action,
                    )
                )
        for metric, (issue, label, impact) in _NODE.items():
            band = policy.disk if metric == "node_disk_utilization" else policy.saturation
            for item in ctx.series(metric):
                findings.append(
                    threshold_finding(
                        ctx,
                        self.name,
                        item,
                        band.classify(stat(item, "recent_avg")),
                        band.medium,
                        issue=issue,
                        category=Category.CAPACITY,
                        label=label,
                        impact=impact,
                        action="Find the largest consumers on the node, then move, limit or resize them.",
                    )
                )
        findings += self._availability(ctx)
        found = [f for f in findings if f]
        required = [
            k
            for k in ctx.missing_metrics
            if k in BY_KEY and not BY_KEY[k].optional and BY_KEY[k].family != "network"
        ]
        return AgentOutput(
            agent=self.name,
            summary=describe_findings(found, "Collected metrics stayed within their thresholds."),
            findings=found,
            missing_data=[
                f"{BY_KEY[k].title}: no matching series in the connected Prometheus." for k in required
            ],
            highlights={
                "components": sorted({e.component for e in ctx.series("request_rate")}),
                "series": len(ctx.of_kind("timeseries")),
            },
        )

    def _availability(self, ctx: AgentContext) -> list[Finding]:
        findings = []
        for total in ctx.series("targets_total"):
            up = ctx.series_for("targets_up", total.component)
            if up is None:
                continue
            now, configured = stat(up, "last"), stat(total, "last")
            if now >= configured:
                continue
            name = total.component
            findings.append(
                make_finding(
                    self.name,
                    "instances_not_responding",
                    Category.AVAILABILITY,
                    Priority.HIGH if now / configured <= 0.5 else Priority.MEDIUM,
                    total.resource,
                    [up, total],
                    title=f"{now:.0f} of {configured:.0f} instances of {name} respond to metrics scrapes",
                    description=f"Prometheus is configured to scrape {configured:.0f} instances of {name}, and {now:.0f} "
                    "responded at the end of the window.",
                    impact="The remaining instances may be carrying the full load.",
                    action="Check whether the missing instances are stopped, unhealthy or unreachable from Prometheus.",
                    facts=[f"Configured instances: {configured:.0f}. Responding: {now:.0f}."],
                    confidence=0.8,
                    limitations=[
                        "A failed scrape can also mean a network or configuration problem between Prometheus and the instance."
                    ],
                )
            )
        return findings
