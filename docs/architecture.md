# Architecture

The platform scans running infrastructure, compares it with uploaded blueprints, and explains what it finds.
Its design follows from one rule: **every statement in a report must be traceable to something that was observed or
declared.** All diagrams are in [diagrams/](diagrams/README.md).

## Components

| Component | Responsibility | Code |
|---|---|---|
| Dashboard | Shows connections, scans, findings, the map and reports | [frontend/src](../frontend/src) |
| API | Validates input, stores data, streams progress, exports reports | [backend/app/api](../backend/app/api) |
| Worker | Claims scans and runs the supervisor. A separate process, so a slow scan never blocks the API | [backend/app/worker.py](../backend/app/worker.py) |
| Supervisor | A LangGraph graph that collects, delegates, merges and checks | [backend/app/orchestration](../backend/app/orchestration) |
| Agents | One area of analysis each, see [agent-workflow.md](agent-workflow.md) | [backend/app/agents](../backend/app/agents) |
| Connectors | Read one kind of source and return normalized evidence | [backend/app/connectors](../backend/app/connectors) |
| LLM providers | One interface for mock, Ollama, OpenAI and Anthropic | [backend/app/llm](../backend/app/llm) |
| PostgreSQL | Stores everything, and is also the scan queue | [backend/app/database](../backend/app/database) |

## From telemetry to report

1. The API stores a `queued` scan. A unique index allows one active scan per environment, so duplicates are refused
   by the database and not only by the UI.
2. A worker claims it with `FOR UPDATE SKIP LOCKED` and sends heartbeats while it works.
3. Connectors collect in parallel. A source that fails becomes a recorded gap, not a failed scan.
4. Each item becomes **evidence** with a reference such as `E-014`, its source, the exact query, and the time.
5. The supervisor starts only the agents that have data. They run in parallel and return structured findings.
6. Findings about the same problem on the same component are merged. Findings that cite unknown evidence are dropped.
7. The report agent assembles the report from those findings. A model may write the summary.

## Observed, declared and inferred

| Kind | Meaning | Example |
|---|---|---|
| Observed | Read from a live source in this scan | 1 of 2 replicas is ready |
| Declared | Read from a blueprint | The manifest asks for 3 replicas |
| Inferred | Concluded by a rule or a model | The engine may cause the gateway errors |

The three are stored separately, shown separately, and never promoted from one to the next.

## Rules calculate, models explain

Thresholds, measurements, priorities and findings come from deterministic Python. A language model can only add a
summary and hypotheses, both marked as inference. Its output must match a schema, may cite only existing evidence, and
may contain only numbers that appear in its input. Anything else is discarded. The platform is therefore fully useful
without a model, and a wrong model answer cannot invent a metric. See [decision 3](decisions/0003-rules-find-models-explain.md).

## Failure handling

| Failure | Behavior |
|---|---|
| A source is down or slow | Time limit, one retry for temporary errors, then a recorded gap. The scan ends as `partial` |
| An agent fails | One retry. Other agents continue, and the report says which area was not analyzed |
| The model fails or returns bad output | Built-in wording is used and the report says so |
| The worker stops cleanly | It finishes within 20 seconds or returns the scan to the queue |
| The worker disappears | After two minutes without a heartbeat the scan is queued again once, then marked failed |
| The database schema is outdated | API readiness fails and the worker refuses to start |

## Security

- **Read-only.** Connectors only have code for reading, and the supplied Kubernetes role allows only `get` and `list`.
- **Credentials** for connections are encrypted with `APP_SECRET_KEY`, never returned by the API, and must be entered
  again when the address of a connection changes. Model keys and cloud endpoints come only from the environment.
- **Untrusted input.** Blueprints, logs and Kubernetes text are data. Files are parsed and never executed, Helm
  templates are not rendered, and text sent to a model is delimited and escaped. A model has no tools it could misuse.
- **Redaction** happens before logs are stored or shared. Only error patterns and a few samples are kept.
- **Network.** The API has no user accounts, so every port is bound to `127.0.0.1` and unknown host names are refused.
  See [limitations.md](limitations.md) before you expose it.

## Decisions

The reasons behind the main choices are in [decisions/](decisions/README.md).
