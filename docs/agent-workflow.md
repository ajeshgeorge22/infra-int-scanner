# Agent workflow

The [supervisor workflow](diagrams/README.md#supervisor-workflow) has nine steps. An agent is a Python class with one
area of responsibility. It reads evidence that was already collected and returns structured output, so agents need no
access to your systems.

## Agents

| Agent | Runs when there is | Looks for |
|---|---|---|
| Blueprint | A blueprint | Missing limits and health checks, single instances, changeable image tags. A gap that is already closed in the cluster appears as a difference instead |
| Kubernetes operations | Kubernetes data | Unready workloads, restarts, memory kills, failed scheduling, unbound volumes, differences from the blueprint |
| Metrics | Metrics | Slow responses, errors, CPU and memory saturation, node pressure, missing instances |
| Network performance | Metrics | Slow calls between services, connection errors, dropped packets, throughput |
| Logs | Log data | Repeated errors, timeouts, dependency failures, resource exhaustion, authentication problems |
| Reliability and capacity | Any workload data | Growing queues, autoscalers at their maximum, single points of failure, growth toward a limit |
| Workload specialist | Metrics | Time to first token, token rate, batching, GPU use, playback start, rebuffering, consumer lag |
| Report | Always | Nothing new. It assembles the report |

The supervisor skips an agent when its input is missing, and says so. Bandwidth is only described as a limit when its
capacity was measured, and the network agent does not diagnose routing.

## Output

Each agent returns `AgentOutput` ([domain.py](../backend/app/models/domain.py)): a summary, findings, missing data and
model hypotheses. A finding answers these questions:

| Question | Field |
|---|---|
| What was observed? | `description`, `facts` |
| Which resource? | `resource`, `component` |
| When? | `observed_from`, `observed_to` |
| What supports it? | `evidence_refs` |
| Why does it matter? | `impact` |
| What should change? | `recommended_action`, `remediation` |
| How certain is it? | `confidence`, `inferences`, `limitations` |

## Priority

| Priority | Definition |
|---|---|
| Critical | Users are losing service now: no ready replicas, or at least a quarter of requests fail |
| High | Users are measurably affected now, or a resource is close enough to its limit that failure is likely |
| Medium | A degradation or resilience gap that would affect users if load grew or one instance failed |
| Low | A configuration gap with no measured effect in this scan |
| Informational | Context or missing telemetry |

The thresholds behind these are in [policy.py](../backend/app/models/policy.py), and every report repeats the
definitions. Confidence says how directly the evidence supports a finding. It drops when there are few samples, when
only a part of them crosses the threshold, or when the finding rests on log text.

## Merge and check

- **Duplicates.** Findings with the same issue on the same component become one, with the evidence of all agents.
- **Correlation.** If a component and something it depends on both have problems in the same period, the report names
  this as a possible relationship and says that timing does not prove a cause.
- **Conflicts.** Observations that contradict each other, such as Kubernetes reporting ready pods that do not answer
  scrapes, are listed instead of being resolved silently.
- **Evidence.** A finding without valid references is removed, and the removal is noted in the report.

## Corrective measures

Every rule has a guide in [remediation.py](../backend/app/agents/remediation.py): steps, read-only commands, a hint for
optimization, and how to tell that it is done. If the workload was seen in Kubernetes, the guide also shows a manifest
with figures calculated from the measurements. The platform never applies any of it.

## Follow-up of marked findings

After the agents have finished, the supervisor compares the result with what users marked in earlier scans of the same
environment ([follow_up.py](../backend/app/orchestration/follow_up.py)). A finding marked as corrected that is still
there is reported again, with a warning in the progress, the report and the dashboard. Choose a time range that starts
after your change, or measurements from before it count as well.

## Statistics per node

[nodes.py](../backend/app/orchestration/nodes.py) calculates the minimum, average, 95th percentile and peak of CPU,
memory, disk and network for every node, lists the workloads on it with their share, and compares reserved with used
capacity. What was not measured is listed instead of estimated.

## Add an agent

1. Create a class in `backend/app/agents/` that extends `Agent` and implements `relevant` and `analyze`.
2. Add its name to `AgentName` and the class to `agents/registry.py`.
3. Add a guide for each new rule to `agents/remediation.py`. A test fails if one is missing.
4. Add tests with a healthy and an unhealthy case in `backend/tests/agents/`.

The dashboard and the supervisor read the registry, so nothing else has to change.
