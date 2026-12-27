# Implementation status

Last updated: 2026-12-27. Results are from the development machine described in
[environment-assessment.md](environment-assessment.md).

## Plan and progress

| Phase | Result |
|---|---|
| 1. Environment assessment | Done |
| 2. Architecture | Done. All 9 diagrams were rendered to check them |
| 3. Backend | Done |
| 4. Connectors | Done. Splunk only against recorded responses |
| 5. Agents and supervisor | Done |
| 6. Model providers | Done. Cloud providers and Ollama only against a local stand-in |
| 7. Dashboard | Done |
| 8. Local demo | Done: Compose with simulated services, and kind with three real test apps |
| 9. Operational quality | Done, see below |
| 10. Documentation and CI | Done. The CI workflow runs on every push to `main` and on pull requests |
| 11. Final verification | Done |
| Added later: statistics per node, corrective measures, marked findings with a check in the next scan, new dashboard design | Done |

## How each part was tested

| Part | How |
|---|---|
| Prometheus, Grafana, Elasticsearch, PostgreSQL | Real local services |
| Kubernetes, including the read-only role | Real API of a kind cluster with three nodes |
| Language model, video stream, shop of microservices | Real test apps in that cluster, see below |
| Statistics per node | The three cluster nodes, and node_exporter in the Compose demo |
| Marked findings | Real corrections in the cluster, followed by new scans |
| Complete flow: baseline, degraded, comparison | Real local services, both demos |
| Dashboard | Unit tests, and Chromium against the real API and worker |
| Failures: slow, unavailable, unauthorized or incomplete sources | Fixture server |
| Splunk, GPU metrics, failing pods | Fixture server only |
| OpenAI, Anthropic, Ollama | Local HTTP stand-in only. **Needs your credentials or a local model** |
| Mock provider | Used in all tests and in the demo |

## Test results

All of these ran on 2026-12-27 on the final code, on Windows 11 with Docker Desktop.

| Check | Result |
|---|---|
| Backend tests | 315 passed |
| API and supervisor tests on PostgreSQL 17 | 71 passed |
| Frontend unit tests | 52 passed |
| Browser tests in Chromium | 9 passed |
| `ruff`, `mypy`, `eslint`, `tsc`, production build | No errors |
| Kubernetes manifests (`kubeconform`) | 40 valid |
| Links, credentials and unfinished code (`check_repo.py`) | No problems |

### Test apps in Kubernetes

Each app was deployed, put under load, scanned and removed, one after the other.

| App | What the scan found |
|---|---|
| Language model: Qwen2.5 0.5B with llama.cpp | 8 findings. CPU at 99.9% of its limit, 11 requests waiting on average, first token after 13.4 s (p95), 31.8 tokens per second |
| Video: live HLS stream, up to 90 players | 7 findings, among them high CPU use and an origin with a single instance |
| Shop: five services and Redis | 15 findings, 7 of them high. `cart` at 97.6% of its CPU limit slowed `orders` to 4.5 s (p95) |

Then findings were corrected, marked and scanned again:

| App | Result of the next scan |
|---|---|
| Video | Two corrections confirmed. A third, marked but not made on purpose, was reported as still present |
| Shop | The proposed second replica of `cart` was applied. Its CPU use fell to about 47%, close to the predicted 49%. No high findings were left, and `orders` answered 84% faster (p95 average) at 2.3 times the requests |

### Checks on the running demo

These scenarios and checks ran on the version before the additions. `degraded` and `baseline` ran again afterwards.

| Check | Result |
|---|---|
| `baseline` | Only the blueprint gaps, no false alarms |
| `latency`, `cpu`, `memory`, `errors`, `queue`, `degraded`, `replicas` | Each one led to the findings listed in [local-demo.md](local-demo.md#scenarios) |
| 69 reported averages, calculated again directly from Prometheus | All within 3% |
| Worker stopped during a scan | It finished the scan first |
| Worker killed during a scan | The scan started again after two minutes and completed |
| Kubernetes account of the demo | Could list pods and nodes. Could not read secrets, change anything, or read other namespaces |
| Search for credentials in logs, reports, API responses and a database dump | None found |

## Problems found by testing, now fixed

| Problem | Found by |
|---|---|
| A normal pod start was reported as failing health checks | The first scan of a real cluster |
| Choosing two filters at once lost one of them, so the comparison page never loaded | Browser test |
| Pods removed by a rollout were reported as problems | A scan of a real cluster |
| A report section said that no finding used its measurements, although some did | Reading the sample report |
| `scenario replicas kind` stopped with an error while a pod was shutting down (script, checked by hand) | Running every scenario |
| Sorting scans by duration did nothing on SQLite | Looking at the rendered page |
| Oversized uploads without a length header were not refused | API test |
| Percentages were compared as relative changes | Looking at the rendered page |
| After a rollout, memory use was reported as 88% of the limit instead of 50%, because removed pods still counted | Correcting the shop and scanning again |
| Limits and health checks that were added in the cluster were still reported as missing, because the blueprint lacked them | Correcting the shop and scanning again |
| A container without a scraped port was reported as an instance that does not respond | Scanning the video app |
| Charts with more than six lines left out the busiest service | Looking at the rendered page |
| The comparison page showed "Comparing" forever when only one scan was chosen | Browser test |
| Browser tests failed when they ran a second time | Running them twice |

## Blockers

None. Verifying the cloud model providers and Splunk needs accounts that were not available.
