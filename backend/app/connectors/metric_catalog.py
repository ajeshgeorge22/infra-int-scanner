"""Predefined operational queries.

Each entry lists candidate PromQL expressions in preference order. For every component, the first one that returns data
wins, so services with different metric names can be measured side by side. Nodes use one expression for all, because
exporters name the same node differently. The expression used is recorded as provenance. `$by` is the label that identifies a component,
`$scope` is an optional label matcher and `$rate` is the rate window.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from string import Template


@dataclass(frozen=True)
class MetricDef:
    key: str
    title: str
    unit: str
    family: str
    queries: tuple[str, ...]
    entity: str = "component"  # or "node"
    assumptions: tuple[str, ...] = field(default=())
    optional: bool = False  # Not reported as missing unless the workload profile needs it.
    extra_label: str | None = None  # A second label kept in the grouping, such as the upstream name.
    extra_word: str = "to"

    def render(self, by: str, scope: str, rate: str, template: str) -> str:
        return Template(template).safe_substitute(by=by, scope=scope, rate=rate)


def _hist(metric: str, q: float, by: str = "$by") -> str:
    return f"histogram_quantile({q}, sum by ({by}, le) (rate({metric}_bucket{{$scope}}[$rate])))"


_HIST_NOTE = (
    "Percentiles are interpolated from histogram buckets, so precision is limited by bucket width.",
)
_CPU = 'rate(container_cpu_usage_seconds_total{container!="",$scope}[$rate])'
_MEMORY = 'container_memory_working_set_bytes{container!="",$scope}'


def _of_limit(usage: str, limit: str) -> str:
    """Use as a share of the limit, counting only containers that have one. Without the match, containers without a limit
    and pods that a rollout removed (their last values stay visible for minutes) would push the share above its real value."""
    return (
        f"sum by ($by) ({usage} and on (namespace, pod, container) {limit}) / "
        f"sum by ($by) ({limit} and on (namespace, pod, container) {usage})"
    )


_LIMIT_NOTE = (
    "Saturation is usage divided by the configured limit, not by node capacity. Containers without a limit do not count.",
)

CATALOG: tuple[MetricDef, ...] = (
    # Requests
    MetricDef(
        "request_rate",
        "Request rate",
        "req/s",
        "requests",
        ("sum by ($by) (rate(http_requests_total{$scope}[$rate]))",),
    ),
    MetricDef(
        "error_ratio",
        "Error ratio",
        "ratio",
        "requests",
        (
            '(sum by ($by) (rate(http_requests_total{status=~"5..",$scope}[$rate])) '
            "or 0 * sum by ($by) (rate(http_requests_total{$scope}[$rate]))) "
            "/ (sum by ($by) (rate(http_requests_total{$scope}[$rate])) > 0)",
        ),
        assumptions=("Only HTTP 5xx responses count as errors.",),
    ),
    MetricDef(
        "latency_p50",
        "Latency p50",
        "s",
        "requests",
        (_hist("http_request_duration_seconds", 0.5),),
        assumptions=_HIST_NOTE,
    ),
    MetricDef(
        "latency_p95",
        "Latency p95",
        "s",
        "requests",
        (_hist("http_request_duration_seconds", 0.95),),
        assumptions=_HIST_NOTE,
    ),
    MetricDef(
        "latency_p99",
        "Latency p99",
        "s",
        "requests",
        (_hist("http_request_duration_seconds", 0.99),),
        assumptions=_HIST_NOTE,
    ),
    # Resources
    MetricDef(
        "cpu_usage",
        "CPU usage",
        "cores",
        "resources",
        (
            'sum by ($by) (rate(container_cpu_usage_seconds_total{container!="",$scope}[$rate]))',
            "sum by ($by) (rate(process_cpu_seconds_total{$scope}[$rate]))",
        ),
    ),
    MetricDef(
        "cpu_saturation",
        "CPU saturation",
        "ratio",
        "resources",
        (
            _of_limit(_CPU, 'kube_pod_container_resource_limits{resource="cpu",$scope}'),
            _of_limit(
                _CPU,
                '(container_spec_cpu_quota{container!="",$scope} / container_spec_cpu_period{container!="",$scope})',
            ),
            "sum by ($by) (rate(process_cpu_seconds_total{$scope}[$rate])) / sum by ($by) (app_cpu_limit_cores{$scope})",
        ),
        assumptions=_LIMIT_NOTE,
    ),
    MetricDef(
        "memory_usage",
        "Memory usage",
        "bytes",
        "resources",
        (
            'sum by ($by) (container_memory_working_set_bytes{container!="",$scope})',
            "sum by ($by) (process_resident_memory_bytes{$scope})",
        ),
    ),
    MetricDef(
        "memory_saturation",
        "Memory saturation",
        "ratio",
        "resources",
        (
            _of_limit(_MEMORY, 'kube_pod_container_resource_limits{resource="memory",$scope}'),
            _of_limit(_MEMORY, '(container_spec_memory_limit_bytes{container!="",$scope} > 0)'),
            "sum by ($by) (process_resident_memory_bytes{$scope}) / sum by ($by) (app_memory_limit_bytes{$scope})",
        ),
        assumptions=_LIMIT_NOTE,
    ),
    MetricDef(
        "container_restarts",
        "Container restarts (cumulative)",
        "restarts",
        "resources",
        ("sum by ($by) (kube_pod_container_status_restarts_total{$scope})",),
        optional=True,
    ),
    # Availability
    MetricDef(
        "targets_up",
        "Instances responding to scrapes",
        "instances",
        "availability",
        ("sum by ($by) (up{$scope})",),
    ),
    MetricDef(
        "targets_total",
        "Instances configured for scraping",
        "instances",
        "availability",
        ("count by ($by) (up{$scope})",),
    ),
    # Queues and load
    MetricDef(
        "queue_depth",
        "Queue depth",
        "requests",
        "load",
        (
            "sum by ($by) (app_queue_depth{$scope})",
            "sum by ($by) (vllm:num_requests_waiting{$scope})",
            "sum by ($by) (llamacpp:requests_deferred{$scope})",
        ),
    ),
    MetricDef(
        "concurrency",
        "Requests in progress",
        "requests",
        "load",
        (
            "sum by ($by) (app_requests_in_progress{$scope})",
            "sum by ($by) (vllm:num_requests_running{$scope})",
            "sum by ($by) (llamacpp:requests_processing{$scope})",
        ),
    ),
    # Nodes. The second expression of each works with the container metrics of the kubelet alone.
    MetricDef(
        "node_cpu_utilization",
        "Node CPU utilization",
        "ratio",
        "nodes",
        (
            '1 - avg by (instance) (rate(node_cpu_seconds_total{mode="idle"}[$rate]))',
            'sum by (node) (rate(container_cpu_usage_seconds_total{id="/"}[$rate])) / sum by (node) (machine_cpu_cores)',
        ),
        entity="node",
    ),
    MetricDef(
        "node_memory_utilization",
        "Node memory utilization",
        "ratio",
        "nodes",
        (
            "1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)",
            'sum by (node) (container_memory_working_set_bytes{id="/"}) / sum by (node) (machine_memory_bytes)',
        ),
        entity="node",
    ),
    MetricDef(
        "node_disk_utilization",
        "Node root disk utilization",
        "ratio",
        "nodes",
        (
            'max by (instance) (1 - node_filesystem_avail_bytes{mountpoint="/",fstype!~"tmpfs|overlay"} / '
            'node_filesystem_size_bytes{mountpoint="/",fstype!~"tmpfs|overlay"})',
            'max by (node) (container_fs_usage_bytes{id="/",device=~"/dev/.+"} / '
            '(container_fs_limit_bytes{id="/",device=~"/dev/.+"} > 0))',
        ),
        entity="node",
    ),
    MetricDef(
        "node_network_receive",
        "Node network receive",
        "bytes/s",
        "nodes",
        (
            'sum by (instance) (rate(node_network_receive_bytes_total{device!~"lo|veth.*|br-.*|docker.*"}[$rate]))',
            'sum by (node) (rate(container_network_receive_bytes_total{id="/",interface!~"lo|veth.*|br-.*|docker.*"}[$rate]))',
        ),
        entity="node",
    ),
    MetricDef(
        "node_network_transmit",
        "Node network transmit",
        "bytes/s",
        "nodes",
        (
            'sum by (instance) (rate(node_network_transmit_bytes_total{device!~"lo|veth.*|br-.*|docker.*"}[$rate]))',
            'sum by (node) (rate(container_network_transmit_bytes_total{id="/",interface!~"lo|veth.*|br-.*|docker.*"}[$rate]))',
        ),
        entity="node",
    ),
    # What each component uses on each node. Shown in the statistics per node.
    MetricDef(
        "cpu_usage_by_node",
        "CPU usage",
        "cores",
        "nodes",
        (
            'sum by ($by, node) (rate(container_cpu_usage_seconds_total{container!="",node!="",$scope}[$rate]))',
        ),
        extra_label="node",
        extra_word="on",
        optional=True,
    ),
    MetricDef(
        "memory_usage_by_node",
        "Memory usage",
        "bytes",
        "nodes",
        ('sum by ($by, node) (container_memory_working_set_bytes{container!="",node!="",$scope})',),
        extra_label="node",
        extra_word="on",
        optional=True,
    ),
    # Network
    MetricDef(
        "network_receive",
        "Ingress throughput",
        "bytes/s",
        "network",
        (
            "sum by ($by) (rate(container_network_receive_bytes_total{$scope}[$rate]))",
            "sum by ($by) (rate(app_network_receive_bytes_total{$scope}[$rate]))",
        ),
    ),
    MetricDef(
        "network_transmit",
        "Egress throughput",
        "bytes/s",
        "network",
        (
            "sum by ($by) (rate(container_network_transmit_bytes_total{$scope}[$rate]))",
            "sum by ($by) (rate(app_network_transmit_bytes_total{$scope}[$rate]))",
        ),
    ),
    MetricDef(
        "upstream_latency_p95",
        "Service-to-service latency p95",
        "s",
        "network",
        (_hist("upstream_request_duration_seconds", 0.95, "$by, upstream"),),
        extra_label="upstream",
        assumptions=_HIST_NOTE,
    ),
    MetricDef(
        "connection_errors",
        "Connection errors",
        "errors/s",
        "network",
        ("sum by ($by) (rate(upstream_connection_errors_total{$scope}[$rate]))",),
    ),
    MetricDef(
        "packet_drop_ratio",
        "Receive packet drop ratio",
        "ratio",
        "network",
        (
            "sum by (instance) (rate(node_network_receive_drop_total[$rate])) / "
            "(sum by (instance) (rate(node_network_receive_packets_total[$rate])) > 0)",
        ),
        entity="node",
        assumptions=(
            "Interface drops are used as the packet-loss signal; loss elsewhere on the path is not visible.",
        ),
    ),
    MetricDef(
        "tcp_retransmit_ratio",
        "TCP retransmit ratio",
        "ratio",
        "network",
        ("rate(node_netstat_Tcp_RetransSegs[$rate]) / (rate(node_netstat_Tcp_OutSegs[$rate]) > 0)",),
        entity="node",
        optional=True,
    ),
    # Never defaulted: capacity must come from an explicit measurement or provider figure.
    MetricDef("bandwidth_capacity", "Measured bandwidth capacity", "bytes/s", "network", (), optional=True),
    # LLM inference
    MetricDef(
        "ttft_p95",
        "Time to first token p95",
        "s",
        "llm",
        (_hist("llm_time_to_first_token_seconds", 0.95), _hist("vllm:time_to_first_token_seconds", 0.95)),
        optional=True,
        assumptions=_HIST_NOTE,
    ),
    MetricDef(
        "tokens_per_second",
        "Generated tokens per second",
        "tokens/s",
        "llm",
        (
            "sum by ($by) (rate(llm_generated_tokens_total{$scope}[$rate]))",
            "sum by ($by) (rate(vllm:generation_tokens_total{$scope}[$rate]))",
            "sum by ($by) (rate(llamacpp:tokens_predicted_total{$scope}[$rate]))",
        ),
        optional=True,
    ),
    MetricDef(
        "inference_latency_p95",
        "Inference latency p95",
        "s",
        "llm",
        (_hist("llm_inference_duration_seconds", 0.95), _hist("vllm:e2e_request_latency_seconds", 0.95)),
        optional=True,
        assumptions=_HIST_NOTE,
    ),
    MetricDef(
        "batch_size",
        "Average batch size",
        "requests",
        "llm",
        ("avg by ($by) (llm_batch_size{$scope})",),
        optional=True,
    ),
    MetricDef(
        "gpu_utilization",
        "GPU utilization",
        "ratio",
        "llm",
        ("avg by ($by) (DCGM_FI_DEV_GPU_UTIL{$scope}) / 100",),
        optional=True,
    ),
    MetricDef(
        "gpu_memory_utilization",
        "GPU memory utilization",
        "ratio",
        "llm",
        (
            "sum by ($by) (DCGM_FI_DEV_FB_USED{$scope}) / "
            "(sum by ($by) (DCGM_FI_DEV_FB_USED{$scope}) + sum by ($by) (DCGM_FI_DEV_FB_FREE{$scope}))",
        ),
        optional=True,
    ),
    # Streaming
    MetricDef(
        "startup_delay_p95",
        "Playback startup delay p95",
        "s",
        "streaming",
        (_hist("stream_startup_delay_seconds", 0.95),),
        optional=True,
        assumptions=_HIST_NOTE,
    ),
    MetricDef(
        "rebuffer_ratio",
        "Rebuffering ratio",
        "ratio",
        "streaming",
        (
            "sum by ($by) (rate(stream_rebuffer_seconds_total{$scope}[$rate])) / "
            "(sum by ($by) (rate(stream_watch_seconds_total{$scope}[$rate])) > 0)",
        ),
        optional=True,
    ),
    MetricDef(
        "playback_error_ratio",
        "Playback error ratio",
        "ratio",
        "streaming",
        (
            "sum by ($by) (rate(stream_playback_errors_total{$scope}[$rate])) / "
            "(sum by ($by) (rate(stream_playback_starts_total{$scope}[$rate])) > 0)",
        ),
        optional=True,
    ),
    MetricDef(
        "segment_latency_p95",
        "Segment delivery latency p95",
        "s",
        "streaming",
        (_hist("stream_segment_delivery_seconds", 0.95),),
        optional=True,
        assumptions=_HIST_NOTE,
    ),
    MetricDef(
        "cdn_throughput",
        "CDN throughput",
        "bytes/s",
        "streaming",
        ("sum by ($by) (rate(cdn_bytes_total{$scope}[$rate]))",),
        optional=True,
    ),
    MetricDef(
        "concurrent_sessions",
        "Concurrent sessions",
        "sessions",
        "streaming",
        ("sum by ($by) (stream_active_sessions{$scope})",),
        optional=True,
    ),
    # Data processing
    MetricDef(
        "consumer_lag",
        "Consumer lag",
        "messages",
        "data",
        ("sum by ($by) (kafka_consumergroup_lag{$scope})",),
        optional=True,
    ),
    MetricDef(
        "job_failures",
        "Failed jobs",
        "jobs",
        "data",
        ("sum by ($by) (kube_job_status_failed{$scope})",),
        optional=True,
    ),
)

BY_KEY: dict[str, MetricDef] = {m.key: m for m in CATALOG}
