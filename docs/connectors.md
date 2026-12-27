# Connectors

Connections belong to an environment and are added on the Connections page. Every connector only reads, uses a time
limit, limits how much it accepts, and does not follow redirects. When a source lacks something, the report lists it as
missing.

**Addresses.** The backend makes the requests. From Docker, `localhost` is the container itself; use
`host.docker.internal` for a service on your machine.

**What has been tested**

| Connector | Live service | Fixture server |
|---|---|---|
| Prometheus | Yes, 3.5 | Yes |
| Grafana | Yes, 12.1 | Yes |
| Kubernetes | Yes, a kind cluster | Yes |
| Elasticsearch | Yes, 9.1 | Yes |
| Splunk | **No** | Yes |

## Kubernetes

Reads deployments, stateful sets, daemon sets, pods, services, events, volume claims and autoscalers in the namespaces
you name, and optionally node status and recent pod logs. It never reads secrets or config maps.

1. Create a read-only account. [monitoring.yaml](../deploy/kubernetes/monitoring.yaml) contains the account
   `infra-intelligence-reader` and its roles. Give it access to a namespace with a role binding, as in
   [shop.yaml](../deploy/kubernetes/apps/shop.yaml).
2. Create a token: `kubectl -n monitoring create token infra-intelligence-reader --duration=168h`
3. Enter the API server address, the token, and the cluster CA certificate.

Two other ways are available through the API:

- `"auth": "kubeconfig"` with `"kubeconfig_file": "name.yaml"` reads a file from `deploy/kubeconfig/`. Files that start
  external programs to sign in (`exec` or `auth-provider`) are refused.
- `"auth": "in_cluster"` uses the service account when the platform itself runs in the cluster.

## Prometheus

Metrics are grouped by one label that names the component, `service` by default. Set **Label that names a component**
if yours is `app` or `job`, and use **Limit to labels** to select one system in a shared Prometheus.

The built-in queries expect these metrics. The first available source wins.

| Measurement | Metrics | Comes from |
|---|---|---|
| Request rate, errors | `http_requests_total` with label `status` | Your application |
| Latency p50, p95, p99 | `http_request_duration_seconds` histogram | Your application |
| CPU and memory, usage and saturation | `container_*` with `kube_pod_container_resource_limits`, or `process_*` with `app_cpu_limit_cores` and `app_memory_limit_bytes` | cAdvisor and kube-state-metrics, or your application |
| Restarts, failed jobs | `kube_pod_container_status_restarts_total`, `kube_job_status_failed` | kube-state-metrics |
| Queue depth, concurrency | `app_queue_depth`, `app_requests_in_progress`, or `vllm:*` | Your application or vLLM |
| Service-to-service latency, connection errors | `upstream_request_duration_seconds`, `upstream_connection_errors_total` with label `upstream` | Your application |
| Service throughput | `container_network_*` or `app_network_*` | cAdvisor or your application |
| Node CPU, memory, disk, network, drops, retransmits | `node_*` | node_exporter |
| CPU and memory of each workload on each node | `container_*` with a `node` label | cAdvisor, as set up in [monitoring.yaml](../deploy/kubernetes/monitoring.yaml) |
| Time to first token, tokens per second | `vllm:*`, `llamacpp:*`, or `llm_time_to_first_token_seconds`, `llm_generated_tokens_total` | vLLM, llama.cpp or your application |
| Inference latency, batch size | `llm_inference_duration_seconds`, `llm_batch_size` | Your application |
| GPU use and memory | `DCGM_FI_DEV_*` | NVIDIA DCGM exporter |
| Playback start, rebuffering, errors, segments, CDN | `stream_*`, `cdn_bytes_total` | Your player telemetry and video service |
| Consumer lag | `kafka_consumergroup_lag` | Kafka exporter |

Use is compared with the limit container by container, matched by `namespace`, `pod` and `container`. Containers without
a limit do not count. If the values of removed pods stay visible for minutes after a rollout, set
`track_timestamps_staleness: true` for the cAdvisor job, as in [monitoring.yaml](../deploy/kubernetes/monitoring.yaml).

If your names differ, map them without changing code. **Custom queries** takes JSON with a metric key and PromQL that
returns one series per component:

```json
{ "latency_p95": "histogram_quantile(0.95, sum by (service, le) (rate(my_latency_bucket[5m])))" }
```

The keys are in [metric_catalog.py](../backend/app/connectors/metric_catalog.py) and in `GET /api/v1/meta`.

## Grafana

Lists dashboards so that reports can link to them. Numbers always come from the metrics source, because a dashboard is
a view and not a measurement. Create a service account with the role **Viewer**. If the browser uses a different
address than the backend, set **Browser URL for links**.

## Elasticsearch

Reads warnings and errors from the index pattern you enter. The level field must be a `keyword` field; the default
names follow the Elastic Common Schema. Use an API key with `read` and `view_index_metadata` on those indices only.

## Splunk

Runs one bounded search through the management API, usually on port 8089, with a token. The user needs `search` and
read access to the index. This connector has only been tested against recorded responses, so please report problems.

## How logs are treated

1. Only recent warnings and errors are read, up to a fixed number of lines.
2. Tokens, keys, passwords, credentials in addresses and email addresses are removed.
3. Lines are grouped into patterns. The database keeps the patterns, counts and a few redacted samples, not the log.

Redaction works by pattern, so it cannot recognize every secret. Do not rely on it alone for sensitive logs.

## Blueprints

| Format | What is read |
|---|---|
| Kubernetes YAML | Workloads, containers, limits, probes, services, volumes, and dependencies from addresses in environment variables or the `infra-intelligence/depends-on` annotation |
| Docker Compose | Services, limits, health checks, volumes, `depends_on` |
| Terraform | Resources and the references between them |
| Helm values | Images, replicas and resources. Templates are only recognized, never rendered |
| Markdown, text | Mermaid diagrams, tables and simple statements, as declared information with lower confidence |

Architecture images are not supported. Files are parsed as data and never executed.
