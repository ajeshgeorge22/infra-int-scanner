# Local demo

There are two demos. The platform observes both like any other system, and no finding is written in advance.

| Demo | What runs | Use it to |
|---|---|---|
| [Compose](#compose-demo) | Synthetic services with switchable problems | Try the platform with the least effort |
| [Kubernetes](#kubernetes-demo) | A cluster with three test apps: a real language model, live video, and a shop | See nodes, pods and real workloads |

In the Compose demo the work is synthetic but the load is real: containers use CPU time and memory within fixed limits,
and queues form because requests really wait.

Commands are shown for PowerShell. On Linux, macOS or Git Bash use `./scripts/platform.sh` with the same arguments.

## Compose demo

```powershell
.\scripts\platform.ps1 demo                # platform, workloads, Prometheus, Grafana
.\scripts\platform.ps1 scan 5              # baseline, after about five minutes
.\scripts\platform.ps1 scenario degraded
.\scripts\platform.ps1 scan 5              # again after about five minutes
```

Open <http://localhost:3080>, look at the findings, and compare both scans on **Compare scans**.

`demo --logs` also starts Elasticsearch, which needs about 1 GB of memory, and sends the workloads' errors to it.

| Service | Role |
|---|---|
| `loadgen` | Sends requests at a steady rate, whether or not answers arrive |
| `chat-gateway` | Calls the engine and the store |
| `inference-engine` ×2 | Synthetic text generation: CPU time, a wait, and four workers each |
| `vector-store` | A single small dependency |
| `video-edge` | Reports telemetry of simulated viewers |
| `node-exporter` | Reads the Docker host. On Docker Desktop this is its virtual machine |

No language model runs in the Compose demo and no GPU is simulated. Token counts are synthetic, and GPU metrics are reported as
missing.

## Scenarios

| Scenario | Change | Expect findings about |
|---|---|---|
| `baseline` | Normal load | Blueprint gaps only |
| `latency` | The engine waits 1.5 s per request | Slow responses, slow first token |
| `cpu` | 300 ms CPU time per request, more load | Overload: CPU saturation, a full queue, timeouts and many failed requests |
| `memory` | The engine fills 88% of its memory limit | Memory use |
| `errors` | 15% of generations fail | Error ratio |
| `queue` | Slow generation and twice the load | Overload without high CPU use: a full queue, slow responses, timeouts |
| `degraded` | A mix of the above, plus rebuffering | Several of the above |
| `replicas` | One of two engines stops | An instance that does not respond |

All effects have upper limits in the code, and a scenario ends by itself after 30 minutes. `baseline` restores normal
operation at any time. Findings depend on real load, so numbers differ from run to run. After a switch, wait for
about as long as the scan covers, or the scan also reports the end of the previous scenario.

## Kubernetes demo

Needs `kubectl` and `kind`, and about 2 GB of free memory.

```powershell
.\scripts\platform.ps1 kind                # cluster with three nodes, Prometheus, read-only account
.\scripts\platform.ps1 deploy shop         # deploy an app and connect it: llm, video or shop
.\scripts\platform.ps1 scan 5 shop         # after about five minutes
.\scripts\platform.ps1 scenario load shop  # more users, for at most 30 minutes
.\scripts\platform.ps1 remove shop         # delete the app; its scans stay
```

| App | What runs | Namespace |
|---|---|---|
| `llm` | [Qwen2.5 0.5B Instruct](../demo/llm/Dockerfile), a real language model on CPU with llama.cpp, a gateway that streams its answers, and users who ask questions. The first build downloads about 1.7 GB | `demo-llm` |
| `video` | ffmpeg encodes a live HLS stream in two qualities, an origin and two caching edges deliver it, and players download it and keep a real playback buffer | `demo-video` |
| `shop` | Storefront, catalog, cart, orders and payments, with Redis. `orders` has no limits and no health checks on purpose | `demo-shop` |

Each app is one environment in the dashboard, and [its manifest](../deploy/kubernetes/apps) is also the blueprint of
the scan. Several apps can run at the same time.

The images contain or download third-party software under its own license: Qwen2.5 (Apache-2.0), llama.cpp (MIT),
ffmpeg from Alpine Linux (GPL), and Redis 7.2 (BSD).

**Where to find the cluster.** kind runs every node as a Docker container. In Docker Desktop they are listed under
**Containers** as `infra-demo-control-plane`, `infra-demo-worker` and `infra-demo-worker2`. The **Kubernetes** page of
Docker Desktop shows only its own built-in cluster, which this demo does not use. To look inside:

```powershell
kubectl --kubeconfig .demo/kubeconfig get nodes
kubectl --kubeconfig .demo/kubeconfig get pods -A -o wide
```

The kubeconfig is separate, so your current `kubectl` context does not change. The platform joins kind's Docker network
and signs in with a token that is valid for seven days. Run `deploy` again to renew it.

All nodes share one computer. Each reports all of its CPU cores, memory and disk as its own, so disk use is the same on
every node.

## Correct a finding and check it

1. Deploy `shop`, wait five minutes and scan it. It reports that `orders` has no limits.
2. Open the finding. **Corrective measures** shows the steps and a manifest with limits calculated from measured use.
3. Save the proposed lines as `fix.yaml` and apply them. They are only a part of the manifest, so use `patch`:
   `kubectl --kubeconfig .demo/kubeconfig -n demo-shop patch deployment orders --patch-file fix.yaml`
4. Choose **Mark as corrected**, wait five minutes and scan again. The finding is confirmed as corrected, or reported as
   **Still present** with your note. The scan also says that `orders` now differs from its blueprint, because you
   changed only the cluster.

A mark stays with its environment. A finding marked as **not needed** stays out of the active findings, and you are told
if it becomes more urgent.

## Use your own data

Upload any file from [demo/blueprints](../demo/blueprints) or your own on the **Start scan** page. A scan with only a
blueprint works too, and then contains only declared information.

## Stop and clean up

```powershell
.\scripts\platform.ps1 stop      # keeps all data
.\scripts\platform.ps1 clean     # asks first, then removes containers, volumes and the kind cluster of this project
```

`clean` touches only resources with this project's names. Images stay; remove them with
`docker image rm infra-intelligence/backend:local infra-intelligence/frontend:local infra-intelligence/demo-workload:1.0.0 infra-intelligence/demo-apps:1.0.0
infra-intelligence/demo-llm:1.0.0`.

## Demo without Docker

The [fixture server](../demo/fixtures/server.py) imitates Prometheus, Grafana, Kubernetes, Elasticsearch and Splunk with
recorded shapes and generated values. Everything collected from it is labeled **Fixture data**.

```bash
cd backend && python ../demo/fixtures/server.py --port 9900 --scenario degraded
```

Then add a connection with the address `http://127.0.0.1:9900`.
