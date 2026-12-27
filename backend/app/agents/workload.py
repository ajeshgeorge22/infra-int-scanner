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
    trend,
)
from app.connectors.metric_catalog import BY_KEY
from app.models.domain import AgentName, AgentOutput, Category, Finding, Priority, WorkloadProfile

PROFILE_METRICS: dict[WorkloadProfile, tuple[str, ...]] = {
    WorkloadProfile.LLM_INFERENCE: (
        "ttft_p95",
        "tokens_per_second",
        "inference_latency_p95",
        "queue_depth",
        "batch_size",
        "concurrency",
        "gpu_utilization",
        "gpu_memory_utilization",
    ),
    WorkloadProfile.VIDEO_STREAMING: (
        "startup_delay_p95",
        "rebuffer_ratio",
        "playback_error_ratio",
        "segment_latency_p95",
        "cdn_throughput",
        "concurrent_sessions",
    ),
    WorkloadProfile.DATA_PROCESSING: ("consumer_lag", "job_failures", "queue_depth"),
    WorkloadProfile.MICROSERVICES: ("request_rate", "error_ratio", "latency_p95", "upstream_latency_p95"),
}
_SIGNATURES = {
    WorkloadProfile.LLM_INFERENCE: ("ttft_p95", "tokens_per_second", "gpu_utilization"),
    WorkloadProfile.VIDEO_STREAMING: ("startup_delay_p95", "rebuffer_ratio", "segment_latency_p95"),
    WorkloadProfile.DATA_PROCESSING: ("consumer_lag", "job_failures"),
}


def detect_profiles(ctx: AgentContext) -> list[WorkloadProfile]:
    if ctx.profile != WorkloadProfile.AUTO:
        return [ctx.profile]
    found = [p for p, keys in _SIGNATURES.items() if any(ctx.series(k) for k in keys)]
    if not found and (len(ctx.series("request_rate")) > 1 or ctx.series("upstream_latency_p95")):
        found = [WorkloadProfile.MICROSERVICES]
    return found or [WorkloadProfile.GENERAL]


class WorkloadAgent(Agent):
    name = AgentName.WORKLOAD
    title = "Workload Specialist Agent"
    focus = "measurements specific to the workload type, such as time to first token or playback quality"

    def applies(self, ctx: AgentContext) -> str | None:
        return None if ctx.of_kind("timeseries") else "No metrics were collected."

    def analyze(self, ctx: AgentContext) -> AgentOutput:
        profiles = detect_profiles(ctx)
        findings: list[Finding | None] = []
        if WorkloadProfile.LLM_INFERENCE in profiles:
            findings += self._llm(ctx)
        if WorkloadProfile.VIDEO_STREAMING in profiles:
            findings += self._streaming(ctx)
        if WorkloadProfile.DATA_PROCESSING in profiles:
            findings += self._data(ctx)
        found = [f for f in findings if f]
        measured: dict[str, dict[str, str]] = {}
        missing = []
        for profile in profiles:
            for key in PROFILE_METRICS.get(profile, ()):
                items = ctx.series(key)
                for item in items:
                    measured.setdefault(item.component, {})[item.metric or key] = fmt(
                        stat(item, "recent_avg"), item.unit
                    )
                if not items:
                    missing.append(f"{BY_KEY[key].title}: not reported by any connected source.")
        names = ", ".join(p.value.replace("_", " ").replace("llm", "LLM") for p in profiles)
        return AgentOutput(
            agent=self.name,
            summary=describe_findings(
                found,
                f"Workload type: {names}. Its specific measurements stayed within thresholds."
                if measured
                else f"Workload type: {names}. No type-specific measurements were available.",
            ),
            findings=found,
            missing_data=missing,
            highlights={"profiles": [p.value for p in profiles], "measured": measured},
        )

    def _llm(self, ctx: AgentContext) -> list[Finding | None]:
        findings: list[Finding | None] = []
        for item in ctx.series("ttft_p95"):
            objective = ctx.policy.ttft_p95_objective
            queue = ctx.series_for("queue_depth", item.component)
            findings.append(
                threshold_finding(
                    ctx,
                    self.name,
                    item,
                    ctx.policy.latency_priority(stat(item, "recent_avg"), objective),
                    objective,
                    issue="ttft_above_objective",
                    category=Category.PERFORMANCE,
                    label="Slow first token (p95)",
                    threshold_name="objective",
                    impact="Users wait this long before any output appears.",
                    action="Reduce queueing with more replicas or larger batches, and check prompt length and prefix caching.",
                    extra=[queue] if queue else [],
                    inferences=["Time to first token includes time spent waiting in the queue."]
                    if queue
                    else None,
                )
            )
        for item in ctx.series("tokens_per_second"):
            change = trend(item)
            queue = ctx.series_for("queue_depth", item.component)
            backlog = (
                queue is not None and ctx.policy.queue_depth.classify(stat(queue, "recent_avg")) is not None
            )
            # Lower output is only a problem while requests are waiting; otherwise demand may simply have fallen.
            if change is not None and change <= 1 / ctx.policy.trend_ratio and queue is not None and backlog:
                findings.append(
                    make_finding(
                        self.name,
                        "token_throughput_drop",
                        Category.WORKLOAD_EFFICIENCY,
                        Priority.HIGH,
                        item.resource,
                        [item, queue],
                        title=f"{item.component} generates fewer tokens while requests wait",
                        description=f"Token generation on {item.component} fell to {change * 100:.0f}% of its early-window rate "
                        f"while the queue averaged {fmt(stat(queue, 'recent_avg'), 'requests')}.",
                        impact="The service completes less work although demand is still there.",
                        action="Check for CPU or accelerator contention, smaller batches or a recent model or configuration change.",
                        facts=[
                            f"Early average: {fmt(stat(item, 'early_avg'), item.unit)}. "
                            f"Recent average: {fmt(stat(item, 'recent_avg'), item.unit)}."
                        ],
                        confidence=series_confidence(item, queue),
                    )
                )
        for item in ctx.series("gpu_memory_utilization"):
            findings.append(
                threshold_finding(
                    ctx,
                    self.name,
                    item,
                    ctx.policy.saturation.classify(stat(item, "recent_avg")),
                    ctx.policy.saturation.medium,
                    issue="gpu_memory_high",
                    category=Category.CAPACITY,
                    label="High GPU memory use",
                    impact="Little room is left for longer contexts or larger batches.",
                    action="Check whether the server reserves memory in advance, which is normal, before reducing batch or context size.",
                )
            )
        for item in ctx.series("gpu_utilization"):
            queue = ctx.series_for("queue_depth", item.component)
            if (
                queue
                and stat(item, "recent_avg") < ctx.policy.low_gpu_utilization
                and ctx.policy.queue_depth.classify(stat(queue, "recent_avg"))
            ):
                findings.append(
                    make_finding(
                        self.name,
                        "gpu_underused_with_queue",
                        Category.WORKLOAD_EFFICIENCY,
                        Priority.MEDIUM,
                        item.resource,
                        [item, queue],
                        title=f"The GPU of {item.component} is mostly idle while requests wait",
                        description=f"GPU utilization averaged {fmt(stat(item, 'recent_avg'), 'ratio')} with a queue of "
                        f"{fmt(stat(queue, 'recent_avg'), 'requests')}.",
                        impact="Paid accelerator capacity is not used while users wait.",
                        action="Raise the batch size or concurrency limit and check for a CPU-side bottleneck.",
                        confidence=series_confidence(item, queue),
                    )
                )
        return findings

    def _streaming(self, ctx: AgentContext) -> list[Finding | None]:
        p = ctx.policy
        findings: list[Finding | None] = []
        for metric, objective, issue, label, impact, action in (
            (
                "startup_delay_p95",
                p.startup_delay_p95_objective,
                "startup_delay_high",
                "Slow playback start (p95)",
                "Viewers often leave when playback is slow to start.",
                "Check manifest and first-segment delivery, and serve a lower starting bitrate.",
            ),
            (
                "segment_latency_p95",
                p.segment_latency_p95_objective,
                "segment_latency_high",
                "Slow segment delivery (p95)",
                "Players run out of buffered video when segments arrive late.",
                "Check cache hit ratio and origin load, and compare delivery time with segment length.",
            ),
        ):
            for item in ctx.series(metric):
                findings.append(
                    threshold_finding(
                        ctx,
                        self.name,
                        item,
                        p.latency_priority(stat(item, "recent_avg"), objective),
                        objective,
                        issue=issue,
                        category=Category.PERFORMANCE,
                        label=label,
                        threshold_name="objective",
                        impact=impact,
                        action=action,
                    )
                )
        for metric, band, issue, label, impact, action in (
            (
                "rebuffer_ratio",
                p.rebuffer_ratio,
                "rebuffering_high",
                "Frequent rebuffering",
                "Viewers spend this share of watch time waiting for video.",
                "Compare segment delivery time with segment length, and review the bitrate ladder.",
            ),
            (
                "playback_error_ratio",
                p.playback_error_ratio,
                "playback_errors_high",
                "Playback errors",
                "This share of playback attempts failed.",
                "Group failures by player version, title and region.",
            ),
        ):
            for item in ctx.series(metric):
                findings.append(
                    threshold_finding(
                        ctx,
                        self.name,
                        item,
                        band.classify(stat(item, "recent_avg")),
                        band.medium,
                        issue=issue,
                        category=Category.RELIABILITY,
                        label=label,
                        impact=impact,
                        action=action,
                    )
                )
        return findings

    def _data(self, ctx: AgentContext) -> list[Finding | None]:
        findings: list[Finding | None] = []
        for item in ctx.series("consumer_lag"):
            change = trend(item)
            if change and change >= ctx.policy.trend_ratio:
                findings.append(
                    make_finding(
                        self.name,
                        "consumer_lag_growing",
                        Category.CAPACITY,
                        Priority.MEDIUM,
                        item.resource,
                        [item],
                        title=f"{item.component} is falling behind",
                        description=f"Consumer lag on {item.component} rose to {change:.1f} times its early-window average.",
                        impact="Results arrive later and later, and messages may expire before they are read.",
                        action="Add consumers up to the partition count, or shorten processing time per message.",
                        facts=[f"Recent lag: {fmt(stat(item, 'recent_avg'), item.unit)}."],
                        confidence=series_confidence(item),
                    )
                )
        for item in ctx.series("job_failures"):
            if stat(item, "last") > stat(item, "min"):
                findings.append(
                    make_finding(
                        self.name,
                        "jobs_failing",
                        Category.RELIABILITY,
                        Priority.MEDIUM,
                        item.resource,
                        [item],
                        title=f"Jobs are failing in {item.component}",
                        description=f"Failed jobs in {item.component} rose to {stat(item, 'last'):.0f} during the window.",
                        impact="Expected output is missing or late.",
                        action="Read the logs of the latest failed job and rerun it once the cause is fixed.",
                        confidence=series_confidence(item),
                    )
                )
        return findings
