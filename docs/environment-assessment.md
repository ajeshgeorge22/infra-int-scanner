# Environment assessment

Recorded on 2026-12-27 on the development machine. These are observations of one machine, not general requirements; see [setup.md](setup.md) for those.

## Machine

| Item | Observed |
|---|---|
| OS | Windows 11 Home Single Language, 64-bit (10.0.26300) |
| CPU | Intel Core i5-11300H, 4 cores / 8 threads |
| RAM | 15.7 GB total. 5.9 GB free before Docker Desktop started, 2.7 GB free after |
| Disk | C: 14.4 GB free, D: 24.5 GB free (Docker data lives on D:) |
| GPU | NVIDIA GeForce MX450. Not used by the demo |
| Docker VM | 8 vCPU, 7.6 GB memory (WSL default of half the host RAM) |

## Tools

| Tool | Found | Needed for | Status |
|---|---|---|---|
| Python | 3.12.10 | Backend development | Mandatory for development, present |
| Node.js / npm | 26.15.1 / 11.21.3 | Frontend development | Mandatory for development, present |
| Docker Engine / Compose | 29.10.2 / 5.8.1 | Running the platform | Mandatory, present. The engine was stopped and had to be started |
| Git | 2.47.0 | Source control | Mandatory, present |
| kubectl | 1.36.1 | Kubernetes demo | Optional, present |
| kind | missing | Kubernetes demo | Optional. Downloaded to `.tools/bin` (v0.33.0, SHA-256 verified), not installed system-wide |
| Minikube, Helm | missing | Not used | Not needed |
| Ollama | missing | Local LLM provider | Optional |

## LLM credentials

`OPENAI_API_KEY`, `ANTHROPIC_API_KEY` and `OLLAMA_HOST` were all unset. The demo therefore uses the deterministic mock provider. Live calls to OpenAI, Anthropic and Ollama have not been made from this machine.

## Ports

All candidate ports were free before Docker started. Starting Docker Desktop also restarted an unrelated Compose project that binds 3000, 3001, 5432, 8000 and 9090, so this project defaults to a separate range. Every port is bound to `127.0.0.1` and can be changed in `.env`.

| Service | Port |
|---|---|
| Dashboard | 3080 |
| API | 8180 |
| PostgreSQL | 5480 |
| Prometheus | 9190 |
| Grafana | 3180 |
| Elasticsearch (optional profile) | 9280 |

## Deployment strategy

- Docker Compose is feasible and is the primary path.
- A single-node kind cluster is feasible, but memory is the tight resource on this machine.
- Elasticsearch is an opt-in Compose profile with a 512 MB heap, so the default demo stays small.
- Splunk is not run locally. Its connector is tested against recorded fixtures.
