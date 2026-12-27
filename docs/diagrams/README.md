# Diagrams

GitHub renders these Mermaid diagrams. The text behind them is in [architecture.md](../architecture.md),
[agent-workflow.md](../agent-workflow.md) and [data-model.md](../data-model.md).

## System context

```mermaid
flowchart LR
  engineer([Engineer])
  platform[Infrastructure<br/>Intelligence Platform]
  subgraph sources[Connected systems, read-only]
    k8s[Kubernetes API]
    prom[Prometheus]
    graf[Grafana]
    logs[Elasticsearch / Splunk]
  end
  files[/Blueprint files/]
  llm[Language model, optional]
  engineer -->|starts scans, reads reports| platform
  engineer -->|uploads| files --> platform
  platform -->|reads| k8s & prom & graf & logs
  platform -->|findings, configurable detail| llm
```

## Containers

```mermaid
flowchart TB
  browser([Browser]) -->|localhost:3080| web[frontend<br/>nginx, React build]
  web -->|/api| api[backend<br/>FastAPI]
  api --> db[(PostgreSQL<br/>data and scan queue)]
  worker[worker<br/>LangGraph supervisor and agents] -->|claims queued scans| db
  migrate[migrate<br/>runs once] --> db
  api -->|connection tests| ext[Connected systems]
  worker -->|collects evidence| ext
  worker -.->|optional| llm[Language model]
```

## Agent interaction

Agents never talk to each other. They read the same evidence and return structured results to the supervisor.

```mermaid
flowchart LR
  ev[(Shared evidence)]
  bp[Blueprint model]
  sup{{Supervisor}}
  sup --> a1[Blueprint] & a2[Kubernetes operations] & a3[Metrics] & a4[Network] & a5[Logs] & a6[Reliability and capacity] & a7[Workload specialist]
  ev --> a1 & a2 & a3 & a4 & a5 & a6 & a7
  bp --> a1 & a2 & a6
  a1 & a2 & a3 & a4 & a5 & a6 & a7 --> merge[Merge, correlate, check evidence]
  merge --> rep[Report agent]
```

## Supervisor workflow

```mermaid
stateDiagram-v2
  [*] --> validate_scan
  validate_scan --> load_blueprint
  load_blueprint --> collect_evidence
  collect_evidence --> plan_agents
  plan_agents --> run_agent: one per relevant agent, in parallel
  run_agent --> aggregate_findings
  aggregate_findings --> validate_evidence
  validate_evidence --> generate_report
  generate_report --> persist_results
  persist_results --> [*]
  validate_scan --> abort: invalid scope
  collect_evidence --> abort: nothing collected
  abort --> [*]
```

## Scan lifecycle

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> running: worker claims it
  queued --> cancelled: user cancels
  running --> completed
  running --> partial: a source or agent failed
  running --> failed: error or time limit
  running --> cancelled: user cancels
  running --> queued: worker stopped or lost, once
  completed --> [*]
  partial --> [*]
  failed --> [*]
  cancelled --> [*]
```

## Data ingestion

```mermaid
sequenceDiagram
  participant W as Worker
  participant C as Connector
  participant S as Source
  participant DB as PostgreSQL
  W->>C: collect(time window, scope)
  C->>S: fixed read-only queries
  S-->>C: metrics, objects or log lines
  C->>C: check size, normalize names and units
  C->>C: redact secrets, reduce logs to patterns
  C-->>W: evidence with source, query and time
  W->>W: assign references E-001, E-002
  W->>DB: evidence, findings and report
```

## Database relationships

```mermaid
erDiagram
  environments ||--o{ connections : has
  environments ||--o{ scans : has
  environments ||--o{ finding_marks : remembers
  scans ||--o{ scan_tasks : tracks
  scans ||--o{ scan_events : logs
  scans ||--o{ evidence : collects
  scans ||--o{ findings : raises
  scans ||--o{ recommendations : suggests
  scans ||--o| reports : produces
  blueprints {
    string id PK
    string sha256 UK
    text content
  }
  provider_settings {
    int id PK
    json settings
  }
  workers {
    string id PK
    datetime heartbeat_at
  }
```

Scans keep the identifiers and names of the blueprints they used in `params`, so a blueprint can be deleted
without losing old reports.

## Local deployment

```mermaid
flowchart TB
  subgraph host[Your machine, ports bound to 127.0.0.1]
    subgraph compose[Docker Compose project infra-intelligence]
      platform[frontend, backend, worker, postgres]
      subgraph demo[profile demo]
        load[loadgen] --> gw[chat-gateway] --> inf[inference-engine ×2]
        gw --> store[vector-store]
        video[video-edge]
        prom[Prometheus] -.->|scrapes| gw & inf & store & video & node[node-exporter]
        graf[Grafana] --> prom
      end
      es[(Elasticsearch<br/>profile logs)]
    end
    subgraph kind[kind cluster infra-demo, optional]
      k8sapi[Kubernetes API]
      metrics[Prometheus with kubelet metrics]
      apps[Test apps: llm, video, shop]
      metrics -.->|scrapes| apps
    end
  end
  platform --> prom & graf & es
  platform -->|read-only service account| k8sapi
  platform --> metrics
```

## LLM provider integration

```mermaid
flowchart LR
  agents[Agents and report agent] -->|LLMTask and output schema| iface[LLMProvider]
  iface --> mock[Mock, no network]
  iface --> ollama[Ollama, local]
  iface --> openai[OpenAI]
  iface --> anthropic[Anthropic]
  mock & ollama & openai & anthropic --> check{Schema valid?<br/>References and numbers known?}
  check -->|yes| use[Add as inference]
  check -->|no| drop[Discard, use built-in wording]
```
