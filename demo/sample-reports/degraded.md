# Infrastructure report: Local demo (Compose)

- Scan: `71238dedf8954b5ca5c6395c146e288d`
- Window: 2026-12-27T14:15:55.912922+00:00 to 2026-12-27T14:20:55.912922+00:00
- Overall health: **degraded**. 3 high-priority findings from observed data.
- Generated: 2026-12-27T14:20:57.190908+00:00

## Executive summary

Local demo (Compose) was scanned over 5 minutes. The scan raised 15 findings: 3 high, 9 medium, 3 low. Most urgent: Elevated error ratio on chat-gateway; Elevated error ratio on inference-engine; Frequent rebuffering on video-edge. chat-gateway depends on inference-engine, and both show problems in the same window (elevated error ratio on inference-engine; elevated error ratio on chat-gateway). inference-engine may be contributing to the symptoms on chat-gateway. Matching timing does not prove it.

Key risks:

- Elevated error ratio on chat-gateway
- Elevated error ratio on inference-engine
- Frequent rebuffering on video-edge

## Infrastructure overview

| Item | Count |
|---|---|
| Workloads | 4 |
| Services | Not collected |
| Nodes | 1 |

Related dashboards:

- Demo workloads: `http://localhost:3180/d/infra-demo/demo-workloads`

## Observed architecture

Components seen in telemetry: chat-gateway, inference-engine, vector-store, video-edge.

| From | To | Relationship | Basis |
|---|---|---|---|
| chat-gateway | inference-engine | env reference | declared |
| chat-gateway | vector-store | env reference | declared |
| chat-gateway | inference-engine | calls | observed |
| chat-gateway | vector-store | calls | observed |

## Blueprint comparison

- Files: kubernetes-inference-platform.yaml
- Declared and observed: chat-gateway, inference-engine, vector-store
- Declared but not observed: none
- Observed but not declared: video-edge
- Drift findings: none

## Performance analysis

7 findings in this area.

See F-001, F-002, F-004, F-006, F-008, F-010, F-011.

| Measurement | Recent average | Peak | Evidence |
|---|---|---|---|
| Request rate for chat-gateway | 5.39 req/s | 5.78 req/s | E-005 |
| Request rate for inference-engine | 5.39 req/s | 5.78 req/s | E-006 |
| Request rate for vector-store | 5.36 req/s | 5.84 req/s | E-007 |
| Error ratio for chat-gateway | 6.4% | 8.1% | E-008 |
| Error ratio for inference-engine | 6.3% | 8.1% | E-009 |
| Error ratio for vector-store | 0.0% | 0.0% | E-010 |
| Latency p50 for chat-gateway | 974 ms | 1.05 s | E-011 |
| Latency p50 for inference-engine | 924 ms | 983 ms | E-012 |
| Latency p50 for vector-store | 5 ms | 6 ms | E-013 |
| Latency p95 for chat-gateway | 1.95 s | 2.72 s | E-014 |
| Latency p95 for inference-engine | 1.85 s | 2.57 s | E-015 |
| Latency p95 for vector-store | 17 ms | 21 ms | E-016 |
| Latency p99 for chat-gateway | 2.82 s | 4.21 s | E-017 |
| Latency p99 for inference-engine | 2.59 s | 3.15 s | E-018 |
| Latency p99 for vector-store | 62 ms | 80 ms | E-019 |

## Network analysis

1 finding in this area.

See F-005.

| Measurement | Recent average | Peak | Evidence |
|---|---|---|---|
| Ingress throughput for chat-gateway | 1.1 KiB/s | 1.1 KiB/s | E-053 |
| Ingress throughput for inference-engine | 1.0 KiB/s | 1.1 KiB/s | E-054 |
| Ingress throughput for vector-store | 1.0 KiB/s | 1.1 KiB/s | E-055 |
| Ingress throughput for video-edge | 0 B/s | 0 B/s | E-056 |
| Egress throughput for chat-gateway | 5.8 KiB/s | 6.3 KiB/s | E-057 |
| Egress throughput for inference-engine | 3.2 KiB/s | 3.4 KiB/s | E-058 |
| Egress throughput for vector-store | 2.3 KiB/s | 2.5 KiB/s | E-059 |
| Egress throughput for video-edge | 0 B/s | 0 B/s | E-060 |
| Service-to-service latency p95 for chat-gateway to inference-engine | 1.95 s | 2.72 s | E-061 |
| Service-to-service latency p95 for chat-gateway to vector-store | 25 ms | 35 ms | E-062 |
| Receive packet drop ratio for docker-host | 0.0% | 0.0% | E-063 |

## Reliability analysis

6 findings in this area.

See F-001, F-002, F-003, F-009, F-012, F-014.

| Measurement | Recent average | Peak | Evidence |
|---|---|---|---|
| Instances responding to scrapes for chat-gateway | 1 instance | 1 instance | E-036 |
| Instances responding to scrapes for inference-engine | 2 instances | 2 instances | E-037 |
| Instances responding to scrapes for vector-store | 1 instance | 1 instance | E-038 |
| Instances responding to scrapes for video-edge | 1 instance | 1 instance | E-039 |
| Instances configured for scraping for chat-gateway | 1 instance | 1 instance | E-040 |
| Instances configured for scraping for inference-engine | 2 instances | 2 instances | E-041 |
| Instances configured for scraping for vector-store | 1 instance | 1 instance | E-042 |
| Instances configured for scraping for video-edge | 1 instance | 1 instance | E-043 |

## Capacity analysis

2 findings in this area.

See F-007, F-008.

| Measurement | Recent average | Peak | Evidence |
|---|---|---|---|
| CPU saturation for chat-gateway | 5.0% | 6.3% | E-024 |
| CPU saturation for inference-engine | 66.8% | 72.1% | E-025 |
| CPU saturation for vector-store | 5.8% | 6.4% | E-026 |
| CPU saturation for video-edge | 0.2% | 0.3% | E-027 |
| Memory saturation for chat-gateway | 31.2% | 31.5% | E-032 |
| Memory saturation for inference-engine | 80.2% | 80.2% | E-033 |
| Memory saturation for vector-store | 27.5% | 27.5% | E-034 |
| Memory saturation for video-edge | 27.6% | 27.6% | E-035 |
| Queue depth for inference-engine | 0.25 requests | 6 requests | E-044 |
| Requests in progress for chat-gateway | 4.75 requests | 13 requests | E-045 |
| Requests in progress for inference-engine | 4.30 requests | 12 requests | E-046 |
| Requests in progress for vector-store | 0.10 requests | 2 requests | E-047 |
| Requests in progress for video-edge | 0 requests | 0 requests | E-048 |
| Node CPU utilization for docker-host | 11.8% | 13.5% | E-049 |
| Node memory utilization for docker-host | 37.6% | 38.3% | E-050 |

## Workload-specific analysis

5 findings in this area.

See F-003, F-008, F-009, F-010, F-011.

| Measurement | Recent average | Peak | Evidence |
|---|---|---|---|
| Time to first token p95 for inference-engine | 1.49 s | 2.15 s | E-064 |
| Generated tokens per second for inference-engine | 404 tokens/s | 432 tokens/s | E-065 |
| Inference latency p95 for inference-engine | 1.42 s | 1.45 s | E-066 |
| Average batch size for inference-engine | 2.02 requests | 3.50 requests | E-067 |
| Playback startup delay p95 for video-edge | 4.82 s | 4.85 s | E-068 |
| Rebuffering ratio for video-edge | 5.9% | 6.2% | E-069 |
| Playback error ratio for video-edge | 2.1% | 3.6% | E-070 |
| Segment delivery latency p95 for video-edge | 1.44 s | 1.45 s | E-071 |
| CDN throughput for video-edge | 13.4 MiB/s | 13.5 MiB/s | E-072 |
| Concurrent sessions for video-edge | 40.55 sessions | 43 sessions | E-073 |

## Configuration and observability

2 findings in this area.

See F-013, F-015.

## Statistics per node

### Node docker-host

- Status: unknown

| Measurement | Min | Average | p95 | Peak | Recent | Evidence |
|---|---|---|---|---|---|---|
| Node CPU utilization | 10.8% | 11.8% | 13.2% | 13.5% | 11.8% | E-049 |
| Node memory utilization | 37.3% | 37.8% | 38.2% | 38.3% | 37.6% | E-050 |
| Node network receive | 113 B/s | 113 B/s | 113 B/s | 113 B/s | 113 B/s | E-051 |
| Node network transmit | 1.6 KiB/s | 1.6 KiB/s | 1.6 KiB/s | 1.6 KiB/s | 1.6 KiB/s | E-052 |
| Receive packet drop ratio | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | E-063 |

- Not measured for this node: disk use.
- No Kubernetes connection describes this node, so its conditions, capacity and placement of workloads are unknown.

## Findings

### F-001: Elevated error ratio on chat-gateway

- Priority: **high**
- Category: reliability
- Affected resource: `chat-gateway`
- Observed: 2026-12-27T14:15:55.913000Z to 2026-12-27T14:20:55.913000Z
- Confidence: high (0.95)
- Evidence: E-008

**What happened.** Elevated error ratio on chat-gateway: the recent average was 6.4% against a threshold of 1.0%, over 61 samples.

- Error ratio for chat-gateway averaged 6.4% in the last third of the window and peaked at 8.1%.
- 100% of plotted samples were at or above the threshold of 1.0%.
- The late-window average was 1.5 times the early-window average.

**Why it matters.** This share of requests failed with a server error.

**Recommended action.** Group the errors by endpoint and by dependency, starting with the time they began.

**How to correct it.**

1. Find the endpoint and the dependency with the most failed requests, and note when the failures began.
2. Compare that time with deployments, configuration changes and errors of the services it calls.
3. If a rollout started it, roll back first and look for the cause afterwards.
4. Fix the error that appears first in the logs. Later ones are often consequences.

**Optimization.** Retry only calls that are safe to repeat, with backoff and a limit, so that a short fault does not multiply load.

**Done when.** The error ratio stays below its threshold for a full scan window under normal traffic.

**Limitations.** Only HTTP 5xx responses count as errors.

### F-002: Elevated error ratio on inference-engine

- Priority: **high**
- Category: reliability
- Affected resource: `inference-engine`
- Observed: 2026-12-27T14:15:55.913000Z to 2026-12-27T14:20:55.913000Z
- Confidence: high (0.95)
- Evidence: E-009

**What happened.** Elevated error ratio on inference-engine: the recent average was 6.3% against a threshold of 1.0%, over 61 samples.

- Error ratio for inference-engine averaged 6.3% in the last third of the window and peaked at 8.1%.
- 100% of plotted samples were at or above the threshold of 1.0%.

**Why it matters.** This share of requests failed with a server error.

**Recommended action.** Group the errors by endpoint and by dependency, starting with the time they began.

**How to correct it.**

1. Find the endpoint and the dependency with the most failed requests, and note when the failures began.
2. Compare that time with deployments, configuration changes and errors of the services it calls.
3. If a rollout started it, roll back first and look for the cause afterwards.
4. Fix the error that appears first in the logs. Later ones are often consequences.

**Optimization.** Retry only calls that are safe to repeat, with backoff and a limit, so that a short fault does not multiply load.

**Done when.** The error ratio stays below its threshold for a full scan window under normal traffic.

**Limitations.** Only HTTP 5xx responses count as errors.

### F-003: Frequent rebuffering on video-edge

- Priority: **high**
- Category: reliability
- Affected resource: `video-edge`
- Observed: 2026-12-27T14:15:55.913000Z to 2026-12-27T14:20:55.913000Z
- Confidence: high (0.95)
- Evidence: E-069

**What happened.** Frequent rebuffering on video-edge: the recent average was 5.9% against a threshold of 1.0%, over 61 samples.

- Rebuffering ratio for video-edge averaged 5.9% in the last third of the window and peaked at 6.2%.
- 100% of plotted samples were at or above the threshold of 1.0%.

**Why it matters.** Viewers spend this share of watch time waiting for video.

**Recommended action.** Compare segment delivery time with segment length, and review the bitrate ladder.

**How to correct it.**

1. Compare segment delivery time with segment length in the same window.
2. Find out whether one region, network or title is affected.
3. Add a lower bitrate for viewers on slow connections.

**Optimization.** Tune the player to change bitrate earlier and to keep a longer buffer.

**Done when.** The rebuffering ratio stays below its threshold at the same audience size.

### F-004: Slow responses (p95) on chat-gateway

- Priority: **medium**
- Category: performance
- Affected resource: `chat-gateway`
- Observed: 2026-12-27T14:15:55.913000Z to 2026-12-27T14:20:55.913000Z
- Confidence: high (0.95)
- Evidence: E-014

**What happened.** Slow responses (p95) on chat-gateway: the recent average was 1.95 s against an objective of 1.00 s, over 61 samples.

- Latency p95 for chat-gateway averaged 1.95 s in the last third of the window and peaked at 2.72 s.
- 100% of plotted samples were at or above the objective of 1.00 s.

**Why it matters.** One in twenty requests takes at least this long, and callers may time out.

**Recommended action.** Compare with CPU, queue depth and dependency latency over the same period to find where time is spent.

**How to correct it.**

1. Compare latency with CPU saturation, queue depth and dependency latency in the same window.
2. If the service waits for a dependency, fix that service first.
3. If CPU or the queue is high, add replicas or raise the CPU limit.
4. If none of these is high, profile the slowest endpoint.

**Optimization.** Cache repeated work and call dependencies in parallel where the order does not matter. If this duration is normal for the service, set its own objective in the environment policy.

**Done when.** p95 latency stays below the objective under the same request rate.

**Limitations.** Percentiles are interpolated from histogram buckets, so precision is limited by bucket width.

### F-005: Slow calls (p95) on chat-gateway to inference-engine

- Priority: **medium**
- Category: network
- Affected resource: `chat-gateway`
- Observed: 2026-12-27T14:15:55.913000Z to 2026-12-27T14:20:55.913000Z
- Confidence: high (0.95)
- Evidence: E-061

**What happened.** Slow calls (p95) on chat-gateway to inference-engine: the recent average was 1.95 s against an objective of 1.00 s, over 61 samples.

- Service-to-service latency p95 for chat-gateway to inference-engine averaged 1.95 s in the last third of the window and peaked at 2.72 s.
- 100% of plotted samples were at or above the objective of 1.00 s.

**Why it matters.** Requests to chat-gateway wait at least this long for inference-engine in the slowest 5% of calls.

**Recommended action.** Check the load and queueing of inference-engine before looking at the network path between them.

**How to correct it.**

1. Check CPU, queue depth and errors of the called service. This figure includes its working time.
2. Compare the latency that the called service reports with this one. A large gap points to the network or to waiting for a connection.
3. Set a timeout shorter than the caller's own deadline.

**Optimization.** Reuse connections, batch small calls and cache results that change rarely.

**Done when.** p95 of these calls stays below the objective under the same request rate.

**Inferred, not measured.** This figure includes the time the called service spends working, not only network transit.

**Limitations.** Percentiles are interpolated from histogram buckets, so precision is limited by bucket width.

### F-006: Slow responses (p95) on inference-engine

- Priority: **medium**
- Category: performance
- Affected resource: `inference-engine`
- Observed: 2026-12-27T14:15:55.913000Z to 2026-12-27T14:20:55.913000Z
- Confidence: high (0.95)
- Evidence: E-015

**What happened.** Slow responses (p95) on inference-engine: the recent average was 1.85 s against an objective of 1.00 s, over 61 samples.

- Latency p95 for inference-engine averaged 1.85 s in the last third of the window and peaked at 2.57 s.
- 100% of plotted samples were at or above the objective of 1.00 s.

**Why it matters.** One in twenty requests takes at least this long, and callers may time out.

**Recommended action.** Compare with CPU, queue depth and dependency latency over the same period to find where time is spent.

**How to correct it.**

1. Compare latency with CPU saturation, queue depth and dependency latency in the same window.
2. If the service waits for a dependency, fix that service first.
3. If CPU or the queue is high, add replicas or raise the CPU limit.
4. If none of these is high, profile the slowest endpoint.

**Optimization.** Cache repeated work and call dependencies in parallel where the order does not matter. If this duration is normal for the service, set its own objective in the environment policy.

**Done when.** p95 latency stays below the objective under the same request rate.

**Limitations.** Percentiles are interpolated from histogram buckets, so precision is limited by bucket width.

### F-007: High memory use against its limit on inference-engine

- Priority: **medium**
- Category: capacity
- Affected resource: `inference-engine`
- Observed: 2026-12-27T14:15:55.913000Z to 2026-12-27T14:20:55.913000Z
- Confidence: high (0.95)
- Evidence: E-033

**What happened.** High memory use against its limit on inference-engine: the recent average was 80.2% against a threshold of 75.0%, over 61 samples.

- Memory saturation for inference-engine averaged 80.2% in the last third of the window and peaked at 80.2%.
- 100% of plotted samples were at or above the threshold of 75.0%.

**Why it matters.** Reaching the limit stops the process and loses its work in progress.

**Recommended action.** Check whether memory grows without bound. If usage is steady and legitimate, raise the limit.

**How to correct it.**

1. Look at the memory trend. Steady growth without more load suggests a leak or an unbounded cache.
2. If use is steady and expected, raise the limit.
3. If it grows, bound caches and buffers, and take a heap profile.

**Optimization.** Set the memory request close to normal use, so that the scheduler places the pod where the memory exists.

**Done when.** Peak memory use stays below 75% of the limit for a full load cycle.

**Limitations.** Saturation is usage divided by the configured limit, not by node capacity. Containers without a limit do not count.

### F-008: Slow first token (p95) on inference-engine

- Priority: **medium**
- Category: performance
- Affected resource: `inference-engine`
- Observed: 2026-12-27T14:15:55.913000Z to 2026-12-27T14:20:55.913000Z
- Confidence: high (0.95)
- Evidence: E-064, E-044

**What happened.** Slow first token (p95) on inference-engine: the recent average was 1.49 s against an objective of 1.00 s, over 61 samples.

- Time to first token p95 for inference-engine averaged 1.49 s in the last third of the window and peaked at 2.15 s.
- 95% of plotted samples were at or above the objective of 1.00 s.

**Why it matters.** Users wait this long before any output appears.

**Recommended action.** Reduce queueing with more replicas or larger batches, and check prompt length and prefix caching.

**How to correct it.**

1. Check the queue. If requests wait, add replicas or raise the number that run together.
2. Check prompt length, because long prompts take longer before the first token.
3. Turn on prefix caching if many prompts start with the same text.

**Optimization.** Route requests that share a prefix to the same replica, so that its cache is used.

**Done when.** p95 time to first token stays below the objective at the same request rate.

**Inferred, not measured.** Time to first token includes time spent waiting in the queue.

**Limitations.** Percentiles are interpolated from histogram buckets, so precision is limited by bucket width.

### F-009: Playback errors on video-edge

- Priority: **medium**
- Category: reliability
- Affected resource: `video-edge`
- Observed: 2026-12-27T14:15:55.913000Z to 2026-12-27T14:20:55.913000Z
- Confidence: high (0.95)
- Evidence: E-070

**What happened.** Playback errors on video-edge: the recent average was 2.1% against a threshold of 1.0%, over 61 samples.

- Playback error ratio for video-edge averaged 2.1% in the last third of the window and peaked at 3.6%.
- 100% of plotted samples were at or above the threshold of 1.0%.

**Why it matters.** This share of playback attempts failed.

**Recommended action.** Group failures by player version, title and region.

**How to correct it.**

1. Group failures by player version, title and region.
2. Check manifests, licences and encryption keys of the affected group.

**Optimization.** Test playback of new titles automatically before they are published.

**Done when.** The playback error ratio stays below its threshold.

### F-010: Slow segment delivery (p95) on video-edge

- Priority: **medium**
- Category: performance
- Affected resource: `video-edge`
- Observed: 2026-12-27T14:15:55.913000Z to 2026-12-27T14:20:55.913000Z
- Confidence: high (0.95)
- Evidence: E-071

**What happened.** Slow segment delivery (p95) on video-edge: the recent average was 1.44 s against an objective of 1.00 s, over 61 samples.

- Segment delivery latency p95 for video-edge averaged 1.44 s in the last third of the window and peaked at 1.45 s.
- 100% of plotted samples were at or above the objective of 1.00 s.

**Why it matters.** Players run out of buffered video when segments arrive late.

**Recommended action.** Check cache hit ratio and origin load, and compare delivery time with segment length.

**How to correct it.**

1. Compare delivery time with segment length. Playback stalls when delivery takes longer.
2. Check cache hit ratio and origin load.

**Optimization.** Raise the cache lifetime of segments, which never change after they are published.

**Done when.** p95 delivery time stays well below the segment length.

**Limitations.** Percentiles are interpolated from histogram buckets, so precision is limited by bucket width.

### F-011: Slow playback start (p95) on video-edge

- Priority: **medium**
- Category: performance
- Affected resource: `video-edge`
- Observed: 2026-12-27T14:15:55.913000Z to 2026-12-27T14:20:55.913000Z
- Confidence: high (0.95)
- Evidence: E-068

**What happened.** Slow playback start (p95) on video-edge: the recent average was 4.82 s against an objective of 3.00 s, over 61 samples.

- Playback startup delay p95 for video-edge averaged 4.82 s in the last third of the window and peaked at 4.85 s.
- 100% of plotted samples were at or above the objective of 3.00 s.

**Why it matters.** Viewers often leave when playback is slow to start.

**Recommended action.** Check manifest and first-segment delivery, and serve a lower starting bitrate.

**How to correct it.**

1. Measure manifest and first-segment delivery separately.
2. Start with a lower bitrate and shorter first segments.
3. Check that both are served from the cache.

**Optimization.** Preload the first segments of popular titles at the edge.

**Done when.** p95 start-up delay stays below the objective.

**Limitations.** Percentiles are interpolated from histogram buckets, so precision is limited by bucket width.

### F-012: vector-store is a single instance that others depend on

- Priority: **medium**
- Category: availability
- Affected resource: `vector-store`
- Observed: 2026-12-27T14:15:55.913000Z to 2026-12-27T14:20:56.539330Z
- Confidence: high (0.90)
- Evidence: E-042, E-003

**What happened.** One instance of vector-store is running, and chat-gateway depends on it.

- Running instances: 1.
- Declared dependents: chat-gateway.
- Declared replicas: 1.

**Why it matters.** A restart or node failure interrupts every dependent service until the instance returns.

**Recommended action.** Run at least two replicas of vector-store, or document the accepted downtime if it cannot be replicated.

**How to correct it.**

1. Check whether the service can run more than once: no local state, no exclusive locks.
2. Run at least two replicas, on different nodes.
3. If it must stay single, write down the accepted downtime and test how fast it recovers.

**Optimization.** Add a pod disruption budget, so that maintenance never removes every replica at once.

**Done when.** Two or more replicas are ready, and callers keep working while one is stopped.

### F-013: vector-store has no complete resource limits

- Priority: **low**
- Category: configuration
- Affected resource: `vector-store`
- Observed: 2026-12-27T14:20:56.539330Z to 2026-12-27T14:20:56.539330Z
- Confidence: high (0.95)
- Evidence: E-003

**What happened.** vector-store declares no CPU or memory limit for: app.

- Containers without a complete limit: app.

**Why it matters.** One busy instance can take resources from its neighbours, and saturation cannot be measured against a limit.

**Recommended action.** Set CPU and memory requests and limits from observed usage, then review them after a week.

**How to correct it.**

1. Measure normal and peak use of CPU and memory for each container.
2. Set requests near normal use, and limits above the peak.
3. Review the values after a week of real traffic.

**Optimization.** Add a LimitRange to the namespace, so that new workloads get defaults.

**Done when.** Every container has requests and limits, without throttling or OOMKilled terminations.

### F-014: vector-store is missing health checks

- Priority: **low**
- Category: reliability
- Affected resource: `vector-store`
- Observed: 2026-12-27T14:20:56.539330Z to 2026-12-27T14:20:56.539330Z
- Confidence: high (0.95)
- Evidence: E-003

**What happened.** vector-store declares no complete health checks for: app.

- Containers without complete health checks: app.

**Why it matters.** Traffic can reach an instance that is not ready, and a hung process may not be restarted.

**Recommended action.** Add a readiness check for traffic and a liveness check for recovery.

**How to correct it.**

1. Add a readiness check that fails while the service cannot serve traffic.
2. Add a liveness check that fails only when a restart would help.

**Optimization.** Add a startup probe if the service needs more than a few seconds to start.

**Done when.** Both checks exist, and a rollout does not send traffic to pods that are not ready.

### F-015: vector-store uses an image tag that can change

- Priority: **low**
- Category: configuration
- Affected resource: `vector-store`
- Observed: 2026-12-27T14:20:56.539330Z to 2026-12-27T14:20:56.539330Z
- Confidence: high (0.95)
- Evidence: E-003

**What happened.** kubernetes-inference-platform.yaml\#5 references infra-intelligence/demo-workload:latest without a fixed version.

- Declared image: infra-intelligence/demo-workload:latest.

**Why it matters.** Two instances can run different code, and a rollback may not restore the previous version.

**Recommended action.** Pin the image to a version tag or digest.

**How to correct it.**

1. Find out which version runs now, and pin its version tag or digest.
2. Let the build pipeline update the tag with every release.

**Optimization.** Pin by digest, so that a rollback always returns to the same image.

**Done when.** Every image reference has a version tag or digest.

## Possible relationships

These are inferences. Check them before acting on them.

- chat-gateway depends on inference-engine, and both show problems in the same window (elevated error ratio on inference-engine; elevated error ratio on chat-gateway). inference-engine may be contributing to the symptoms on chat-gateway. Matching timing does not prove it. Evidence: E-061, E-009, E-015, E-033, E-008, E-014.
- The findings on chat-gateway were observed in the same window and may share a cause. Timing alone does not establish which came first. Evidence: E-008, E-014.
- The findings on inference-engine were observed in the same window and may share a cause. Timing alone does not establish which came first. Evidence: E-009, E-015, E-033.
- The findings on video-edge were observed in the same window and may share a cause. Timing alone does not establish which came first. Evidence: E-068, E-069, E-070, E-071.

## Prioritized recommendations

| # | Priority | Action | Why | Findings |
|---|---|---|---|---|
| 1 | high | For chat-gateway, inference-engine: group the errors by endpoint and by dependency, starting with the time they began. | This share of requests failed with a server error. | F-001, F-002 |
| 2 | high | Compare segment delivery time with segment length, and review the bitrate ladder. | Viewers spend this share of watch time waiting for video. | F-003 |
| 3 | medium | For chat-gateway, inference-engine: compare with CPU, queue depth and dependency latency over the same period to find where time is spent. | One in twenty requests takes at least this long, and callers may time out. | F-004, F-006 |
| 4 | medium | Check the load and queueing of inference-engine before looking at the network path between them. | Requests to chat-gateway wait at least this long for inference-engine in the slowest 5% of calls. | F-005 |
| 5 | medium | Check whether memory grows without bound. If usage is steady and legitimate, raise the limit. | Reaching the limit stops the process and loses its work in progress. | F-007 |
| 6 | medium | Reduce queueing with more replicas or larger batches, and check prompt length and prefix caching. | Users wait this long before any output appears. | F-008 |
| 7 | medium | Group failures by player version, title and region. | This share of playback attempts failed. | F-009 |
| 8 | medium | Check cache hit ratio and origin load, and compare delivery time with segment length. | Players run out of buffered video when segments arrive late. | F-010 |
| 9 | medium | Check manifest and first-segment delivery, and serve a lower starting bitrate. | Viewers often leave when playback is slow to start. | F-011 |
| 10 | medium | Run at least two replicas of vector-store, or document the accepted downtime if it cannot be replicated. | A restart or node failure interrupts every dependent service until the instance returns. | F-012 |
| 11 | low | Set CPU and memory requests and limits from observed usage, then review them after a week. | One busy instance can take resources from its neighbours, and saturation cannot be measured against a limit. | F-013 |
| 12 | low | Add a readiness check for traffic and a liveness check for recovery. | Traffic can reach an instance that is not ready, and a hung process may not be restarted. | F-014 |
| 13 | low | Pin the image to a version tag or digest. | Two instances can run different code, and a rollback may not restore the previous version. | F-015 |

## Evidence references

Evidence cited by a finding or relationship. The JSON export lists all collected evidence.

| Ref | Evidence | Basis | Source | Observed at | Query |
|---|---|---|---|---|---|
| E-003 | Declared Deployment vector-store | declared | blueprint | 2026-12-27T14:20:56.539330+00:00 | `kubernetes-inference-platform.yaml#5` |
| E-008 | Error ratio for chat-gateway | observed | Prometheus | 2026-12-27T14:20:55.913000+00:00 | `(sum by (service) (rate(http_requests_total{status=~"5.."}[60s])) or 0 * sum by (service) (rate(http_requests_total{}[60s]))) / (sum by (service) (rate(http_requests_total{}[60s])) > 0)` |
| E-009 | Error ratio for inference-engine | observed | Prometheus | 2026-12-27T14:20:55.913000+00:00 | `(sum by (service) (rate(http_requests_total{status=~"5.."}[60s])) or 0 * sum by (service) (rate(http_requests_total{}[60s]))) / (sum by (service) (rate(http_requests_total{}[60s])) > 0)` |
| E-014 | Latency p95 for chat-gateway | observed | Prometheus | 2026-12-27T14:20:55.913000+00:00 | `histogram_quantile(0.95, sum by (service, le) (rate(http_request_duration_seconds_bucket{}[60s])))` |
| E-015 | Latency p95 for inference-engine | observed | Prometheus | 2026-12-27T14:20:55.913000+00:00 | `histogram_quantile(0.95, sum by (service, le) (rate(http_request_duration_seconds_bucket{}[60s])))` |
| E-033 | Memory saturation for inference-engine | observed | Prometheus | 2026-12-27T14:20:55.913000+00:00 | `sum by (service) (process_resident_memory_bytes{}) / sum by (service) (app_memory_limit_bytes{})` |
| E-042 | Instances configured for scraping for vector-store | observed | Prometheus | 2026-12-27T14:20:55.913000+00:00 | `count by (service) (up{})` |
| E-044 | Queue depth for inference-engine | observed | Prometheus | 2026-12-27T14:20:55.913000+00:00 | `sum by (service) (app_queue_depth{})` |
| E-061 | Service-to-service latency p95 for chat-gateway to inference-engine | observed | Prometheus | 2026-12-27T14:20:55.913000+00:00 | `histogram_quantile(0.95, sum by (service, upstream, le) (rate(upstream_request_duration_seconds_bucket{}[60s])))` |
| E-064 | Time to first token p95 for inference-engine | observed | Prometheus | 2026-12-27T14:20:55.913000+00:00 | `histogram_quantile(0.95, sum by (service, le) (rate(llm_time_to_first_token_seconds_bucket{}[60s])))` |
| E-068 | Playback startup delay p95 for video-edge | observed | Prometheus | 2026-12-27T14:20:55.913000+00:00 | `histogram_quantile(0.95, sum by (service, le) (rate(stream_startup_delay_seconds_bucket{}[60s])))` |
| E-069 | Rebuffering ratio for video-edge | observed | Prometheus | 2026-12-27T14:20:55.913000+00:00 | `sum by (service) (rate(stream_rebuffer_seconds_total{}[60s])) / (sum by (service) (rate(stream_watch_seconds_total{}[60s])) > 0)` |
| E-070 | Playback error ratio for video-edge | observed | Prometheus | 2026-12-27T14:20:55.913000+00:00 | `sum by (service) (rate(stream_playback_errors_total{}[60s])) / (sum by (service) (rate(stream_playback_starts_total{}[60s])) > 0)` |
| E-071 | Segment delivery latency p95 for video-edge | observed | Prometheus | 2026-12-27T14:20:55.913000+00:00 | `histogram_quantile(0.95, sum by (service, le) (rate(stream_segment_delivery_seconds_bucket{}[60s])))` |

## Data coverage

| Source | Type | Status | Evidence items | Notes |
|---|---|---|---|---|
| Prometheus | prometheus | succeeded | 69 | 69 items collected |
| Grafana | grafana | succeeded | 1 | 1 item collected |

Missing data:

- Bandwidth capacity: not measured, so network headroom is unknown. Observed throughput is reported on its own and is not a measure of capacity.
- Connection errors: no matching series in the connected Prometheus.
- GPU memory utilization: not reported by any connected source.
- GPU utilization: not reported by any connected source.
- Node root disk utilization: no matching series in the connected Prometheus.
- Scaling behavior: no Kubernetes connection, so autoscaler state is unknown.

## Limitations

- Findings describe the scan window only. A short window can miss periodic problems.
- Relationships between findings are inferred from declared or observed dependencies and shared timing. They are not proof of cause.
- Kubernetes operations agent was skipped: No Kubernetes data was collected.
- Logs agent was skipped: No log source is connected.

## Priority definitions

- **critical**: Users are losing service now: no ready replicas, or at least a quarter of requests fail.
- **high**: Users are measurably affected now, or a resource is close enough to its limit that failure is likely without action.
- **medium**: A degradation or resilience gap that would affect users if load grew or one instance failed.
- **low**: A configuration or hygiene gap with no measured effect in this scan.
- **informational**: Context or missing telemetry. No action is needed for service health.

_Narrative: mock. Model: mock/deterministic, 6 calls, 0 input and 0 output tokens, estimated cost $0.0000._
