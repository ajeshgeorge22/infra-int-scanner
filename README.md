# Infrastructure Intelligence Platform

Scan your infrastructure with a team of specialized agents. It reads Kubernetes, Prometheus, Grafana and log systems,
compares what runs with your blueprints, and writes a report in which **every finding links to its evidence**.

![Overview page with the health status, what to correct first, the nodes, key measurements and resource charts](docs/images/overview.png)

- **Read-only.** It explains and recommends, and never changes a connected system.
- **Shows the way out.** Every finding comes with corrective steps, and with a manifest based on measured use where
  possible. Mark it as corrected, and the next scan checks whether it is really gone.
- **Traceable.** Each finding names the resource, the time, the exact query and how certain it is.
- **Honest about gaps.** Missing data is listed as missing. Observed, declared and inferred information stay apart.
- **Works without a language model.** Rules find the problems. A model (Ollama, OpenAI or Anthropic) is optional and
  can only add explanations that match the data.

## Quick start

You need Docker with Compose and about 3 GB of free memory. On Windows, in PowerShell:

```powershell
.\scripts\platform.ps1 demo                 # platform and a small monitored sample system
.\scripts\platform.ps1 scan 5               # scan the healthy system after about five minutes
.\scripts\platform.ps1 scenario degraded    # add latency, errors and memory pressure
.\scripts\platform.ps1 scan 5               # scan again after about five minutes
```

On Linux, macOS or Git Bash, use `./scripts/platform.sh` with the same arguments.

Open **<http://localhost:3080>** to read the report and compare both scans. `stop` pauses everything, and `clean`
removes it. To start without the sample system, use `up`. More in [setup](docs/setup.md) and [demo](docs/local-demo.md).

**With Kubernetes:** `kind` creates a local cluster, and `deploy llm`, `deploy video` or `deploy shop` runs a real test
app in it: a small language model, a live video stream, or a shop of five services. See
[the Kubernetes demo](docs/local-demo.md#kubernetes-demo).

## What it looks like

| | |
|---|---|
| ![A finding with its facts, corrective steps and a manifest, confirmed as corrected by a later scan](docs/images/finding.png) **A finding and how to correct it** | ![Load, traffic, statistics and advice for one Kubernetes node](docs/images/nodes.png) **Statistics for every node** |
| ![Map of workloads, services and dependencies](docs/images/map.png) **Observed and declared architecture** | ![Findings that are new, resolved and persistent after a correction](docs/images/compare.png) **What changed after a correction** |
| ![Tasks, results and progress messages of a scan](docs/images/scan.png) **The supervisor at work** | |

The pictures show real scans of the test shop in a local Kubernetes cluster. [Read a complete report](demo/sample-reports/degraded.md),
made from the Compose demo.

## How it works

```mermaid
flowchart LR
  sources[Kubernetes, Prometheus,<br/>Grafana, logs] -->|read-only| collect[Collect evidence]
  files[/Blueprints/] --> collect
  collect --> sup{{Supervisor}}
  sup --> agents[Blueprint, Kubernetes, Metrics,<br/>Network, Logs, Reliability,<br/>Workload agents]
  agents --> check[Merge, correlate,<br/>check evidence]
  check --> report[Report]
  llm[Optional model] -.->|explains| report
  report --> ui[Dashboard, Markdown, JSON]
```

| Agent | Looks at |
|---|---|
| Blueprint | Declared limits, health checks, replicas, dependencies |
| Kubernetes operations | Workload health, restarts, events, differences from the blueprint |
| Metrics | Latency, errors, CPU and memory saturation |
| Network performance | Service-to-service latency, connection errors, throughput |
| Logs | Repeated errors, timeouts, dependency failures |
| Reliability and capacity | Queues, single points of failure, growth toward limits |
| Workload specialist | LLM inference, video streaming and data processing measurements |

Read more about the [architecture](docs/architecture.md), the [agents](docs/agent-workflow.md) and the
[design decisions](docs/decisions/README.md).

## Connect your own system

1. On **Connections**, create an environment and add its data sources. Each one can be tested before use.
2. On **Start scan**, choose sources, a time range and optional blueprints: Kubernetes, Compose, Terraform, Helm values
   or notes.
3. Read the report. Its **Data coverage** section says what could not be measured.

Use accounts with read access only. [Connectors](docs/connectors.md) lists the permissions, and the metrics your
services need to expose.

## Optional language model

Set a key in `.env`, start the platform again, and choose the provider on **Model settings**.

| Provider | Setting |
|---|---|
| Ollama, local | `OLLAMA_BASE_URL`, `OLLAMA_MODEL` |
| OpenAI | `OPENAI_API_KEY`, `OPENAI_MODEL` |
| Anthropic | `ANTHROPIC_API_KEY` |

By default a model receives findings and numbers, but no log text. [Details, cost and data sharing](docs/llm-providers.md).

## Status

| Tested with real local services | Tested with recorded responses only |
|---|---|
| Kubernetes (kind) with an LLM, a video and a microservice app, Prometheus, Grafana, Elasticsearch, PostgreSQL | Splunk, OpenAI, Anthropic, Ollama, GPU metrics |

**There are no user accounts yet, so keep the platform on your own machine.** All ports are bound to `127.0.0.1`.
See [limitations](docs/limitations.md) and the [test results](docs/implementation-status.md).

## Development

Python 3.12, FastAPI, LangGraph, SQLAlchemy and PostgreSQL; React 19, TypeScript, Vite and Tailwind CSS.

```bash
cd backend && pytest            # needs no Docker and no paid service
cd frontend && npm test && npm run test:e2e
```

[Development setup](docs/setup.md#development) · [Testing](docs/testing.md) · [API](docs/api.md) ·
[Data model](docs/data-model.md) · [Troubleshooting](docs/troubleshooting.md) · [Contributing](CONTRIBUTING.md)

## Roadmap

- User accounts and roles
- Scheduled scans and notifications
- Learned baselines next to fixed thresholds
- OpenTelemetry traces as a source
- Verified support for managed Kubernetes services

## License

[Apache License 2.0](LICENSE)
