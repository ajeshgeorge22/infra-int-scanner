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
from app.connectors.metric_catalog import BY_KEY
from app.models.domain import AgentName, AgentOutput, Category, Finding

_METRICS = (
    "network_receive",
    "network_transmit",
    "upstream_latency_p95",
    "connection_errors",
    "packet_drop_ratio",
    "tcp_retransmit_ratio",
    "node_network_receive",
    "node_network_transmit",
)


class NetworkAgent(Agent):
    name = AgentName.NETWORK
    title = "Network Performance Agent"
    focus = "throughput, service-to-service latency, connection errors and packet loss"

    def applies(self, ctx: AgentContext) -> str | None:
        return None if any(ctx.series(m) for m in _METRICS) else "No network telemetry was collected."

    def analyze(self, ctx: AgentContext) -> AgentOutput:
        policy = ctx.policy
        findings: list[Finding | None] = []
        for item in ctx.series("upstream_latency_p95"):
            upstream = item.data["labels"].get("upstream", "its dependency")
            objective = policy.latency_objective_by_component.get(
                upstream, policy.upstream_latency_p95_objective
            )
            findings.append(
                threshold_finding(
                    ctx,
                    self.name,
                    item,
                    policy.latency_priority(stat(item, "recent_avg"), objective),
                    objective,
                    issue=f"upstream_latency_high_{upstream}",
                    category=Category.NETWORK,
                    label="Slow calls (p95)",
                    threshold_name="objective",
                    impact=f"Requests to {item.component} wait at least this long for {upstream} in the slowest 5% of calls.",
                    action=f"Check the load and queueing of {upstream} before looking at the network path between them.",
                    inferences=[
                        "This figure includes the time the called service spends working, not only network transit."
                    ],
                )
            )
        for item in ctx.series("connection_errors"):
            findings.append(
                threshold_finding(
                    ctx,
                    self.name,
                    item,
                    policy.connection_error_rate.classify(stat(item, "recent_avg")),
                    policy.connection_error_rate.medium,
                    issue="connection_errors",
                    category=Category.NETWORK,
                    label="Connection errors",
                    impact="Calls fail before the dependency can answer.",
                    action="Check that the dependency is running and accepting connections, then review pool sizes and timeouts.",
                )
            )
        for metric, issue, label in (
            ("packet_drop_ratio", "packet_loss", "Dropped packets"),
            ("tcp_retransmit_ratio", "tcp_retransmits", "TCP retransmissions"),
        ):
            for item in ctx.series(metric):
                findings.append(
                    threshold_finding(
                        ctx,
                        self.name,
                        item,
                        policy.packet_loss.classify(stat(item, "recent_avg")),
                        policy.packet_loss.medium,
                        issue=issue,
                        category=Category.NETWORK,
                        label=label,
                        impact="Lost packets are sent again, which adds latency to every connection on the node.",
                        action="Check interface errors, queue lengths and the host's network load.",
                    )
                )
        capacities = {e.component: e for e in ctx.series("bandwidth_capacity")}
        for metric in ("network_transmit", "network_receive"):
            for item in ctx.series(metric):
                capacity = capacities.get(item.component)
                if capacity is None or stat(capacity, "recent_avg") <= 0:
                    continue
                used = stat(item, "recent_avg") / stat(capacity, "recent_avg")
                if priority := policy.saturation.classify(used):
                    findings.append(
                        make_finding(
                            self.name,
                            f"{metric}_saturated",
                            Category.NETWORK,
                            priority,
                            item.resource,
                            [item, capacity],
                            title=f"{item.component} uses most of its measured bandwidth",
                            description=f"{item.title} averaged {fmt(stat(item, 'recent_avg'), item.unit)}, which is "
                            f"{used * 100:.0f}% of the capacity reported by the connected source.",
                            impact="Transfers queue as the link fills, which raises latency.",
                            action="Reduce transfer volume with caching or compression, or add bandwidth.",
                            facts=[f"Measured capacity: {fmt(stat(capacity, 'recent_avg'), capacity.unit)}."],
                            confidence=series_confidence(item, capacity),
                        )
                    )
        found = [f for f in findings if f]
        missing = []
        if not capacities:
            missing.append(
                "Bandwidth capacity: not measured, so network headroom is unknown. Observed throughput is reported on its "
                "own and is not a measure of capacity."
            )
        missing += [
            f"{BY_KEY[k].title}: no matching series in the connected Prometheus."
            for k in (
                "network_receive",
                "network_transmit",
                "upstream_latency_p95",
                "connection_errors",
                "packet_drop_ratio",
            )
            if not ctx.series(k)
        ]
        return AgentOutput(
            agent=self.name,
            summary=describe_findings(found, "Network telemetry stayed within its thresholds."),
            findings=found,
            missing_data=missing,
            highlights={
                "throughput": {
                    e.component: {
                        "direction": m.removeprefix("network_"),
                        "recent_avg": stat(e, "recent_avg"),
                    }
                    for m in ("network_receive", "network_transmit")
                    for e in ctx.series(m)
                },
                "capacity_measured": bool(capacities),
            },
        )
