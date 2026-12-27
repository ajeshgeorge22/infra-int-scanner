#!/usr/bin/env bash
# Start, use and remove the platform and its demo. Run without arguments for help.
set -euo pipefail
cd "$(dirname "$0")/.."
export BUILDX_NO_DEFAULT_ATTESTATIONS=1 # Unchanged builds keep their digest, so containers are not recreated.
export MSYS_NO_PATHCONV=1 # Git Bash must not rewrite container paths.

CLUSTER=infra-demo
KUBECONFIG_FILE=.demo/kubeconfig
APPS="llm video shop"
SCENARIOS="baseline latency cpu memory errors queue degraded replicas"

usage() {
  cat <<'TEXT'
Usage: scripts/platform.sh <command>

  init                 Create .env with random secrets (does nothing when it exists)
  up                   Build and start the platform
  demo [--logs]        Start the platform and the Compose demo; --logs adds Elasticsearch (about 1 GB of memory)
  kind                 Start the platform and create the Kubernetes test cluster with Prometheus
  deploy <app>         Deploy a test app in that cluster and connect it: llm, video or shop
  remove <app>         Remove the app from the cluster; its scans stay in the dashboard
  scenario <name> [compose|llm|video|shop]
                       Compose demo: baseline, latency, cpu, memory, errors, queue, degraded or replicas
                       Test apps: baseline or load
  scan [minutes] [compose|llm|video|shop]
                       Scan and wait for the result (default: 5 minutes, compose)
  report               Print the newest report as Markdown
  status               Show the containers
  stop                 Stop the containers and keep all data
  clean [--yes]        Remove the containers, volumes and kind cluster of this project
TEXT
}

fail() { echo "Error: $*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || fail "$1 is required. See docs/setup.md."; }

kind_bin() {
  if command -v kind >/dev/null 2>&1; then echo kind
  elif [ -x .tools/bin/kind.exe ]; then echo .tools/bin/kind.exe
  elif [ -x .tools/bin/kind ]; then echo .tools/bin/kind
  else fail "kind is required for this command. See docs/setup.md."; fi
}

cluster_nodes() { docker ps "$@" --filter "label=io.x-k8s.kind.cluster=${CLUSTER}"; }
cluster_running() { [ -n "$(docker ps -q --filter "name=^${CLUSTER}-control-plane$")" ]; }

compose() {
  local files=(-f compose.yaml)
  if cluster_running; then files+=(-f deploy/compose/compose.kind.yaml); fi
  docker compose --project-directory . "${files[@]}" "$@"
}

cli() { compose --progress quiet run --rm --no-deps -T cli "$@"; }
kube() { kubectl --kubeconfig "$KUBECONFIG_FILE" "$@"; }

init() {
  if [ -f .env ]; then echo ".env exists and was not changed."; return; fi
  local key password
  key=$(head -c 32 /dev/urandom | base64 | tr '+/' '-_' | tr -d '\n')
  password=$(head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n')
  (umask 077; sed -e "s|^APP_SECRET_KEY=.*|APP_SECRET_KEY=${key}|" -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=${password}|" .env.example > .env)
  echo "Created .env with new secrets."
}

port() { local value; value=$(sed -n "s/^$1=//p" .env | tail -n 1 | tr -d '\r'); echo "${value:-$2}"; }

up() {
  need docker; init
  compose up -d --build --wait --wait-timeout 180 backend worker frontend
  echo "Dashboard: http://localhost:$(port DASHBOARD_PORT 3080)"
}

demo() {
  local logs=()
  up
  if [ "${1:-}" = "--logs" ]; then
    logs=(--logs)
    export DEMO_ELASTICSEARCH_URL=http://elasticsearch:9200
    compose --profile logs up -d --wait --wait-timeout 240 elasticsearch
    cli init-logs
  fi
  compose --profile demo up -d --build --wait --wait-timeout 180
  cli register-compose ${logs[@]+"${logs[@]}"}
  echo "Prometheus: http://localhost:$(port PROMETHEUS_PORT 9190)  Grafana: http://localhost:$(port GRAFANA_PORT 3180)"
}

kind_cluster() {
  need docker; need kubectl; init
  local kind; kind=$(kind_bin)
  mkdir -p .demo
  if ! "$kind" get clusters 2>/dev/null | tr -d '\r' | grep -qx "$CLUSTER"; then
    # A separate kubeconfig, so that your own current context stays as it is.
    "$kind" create cluster --config deploy/kubernetes/kind-cluster.yaml --kubeconfig "$KUBECONFIG_FILE" --wait 180s
  elif ! cluster_running; then
    cluster_nodes -aq | xargs docker start >/dev/null
    kube wait --for=condition=Ready node --all --timeout=180s
  fi
  "$kind" export kubeconfig --name "$CLUSTER" --kubeconfig "$KUBECONFIG_FILE" 2>/dev/null
  [ -n "$(kube get nodes -l pool=llm -o name)" ] ||
    fail "This kind cluster comes from an older version of the demo. Remove it with: $kind delete cluster --name $CLUSTER"
  kube apply -f deploy/kubernetes/monitoring.yaml
  kube -n monitoring wait --for=condition=Available deployment --all --timeout=300s
  up
  kube get nodes
  echo "The nodes are containers named ${CLUSTER}-*. Next: scripts/platform.sh deploy llm, video or shop"
}

check_app() { case " $APPS " in *" ${1:-} "*) [ -n "${1:-}" ] || fail "Choose an app: $APPS" ;; *) fail "Choose an app: $APPS" ;; esac; }

deploy() {
  local app=${1:-} kind token ca existed; check_app "$app"
  kind=$(kind_bin)
  if ! cluster_running || ! kube get namespace monitoring >/dev/null 2>&1; then kind_cluster; fi
  docker build -q --provenance=false -t infra-intelligence/demo-apps:1.0.0 demo/apps >/dev/null
  "$kind" load docker-image infra-intelligence/demo-apps:1.0.0 --name "$CLUSTER"
  if [ "$app" = llm ]; then
    echo "Building the language model image. The first time, this downloads about 1.7 GB."
    docker build -q --provenance=false -t infra-intelligence/demo-llm:1.0.0 demo/llm >/dev/null
    "$kind" load docker-image infra-intelligence/demo-llm:1.0.0 --name "$CLUSTER" --nodes "$(kube get nodes -l pool=llm -o 'jsonpath={.items[*].metadata.name}' | tr -d '\r')"
  fi
  existed=$(kube get namespace "demo-$app" --ignore-not-found -o name)
  kube apply -f "deploy/kubernetes/apps/$app.yaml"
  # The image keeps its tag, so running pods would not notice a new build.
  if [ -n "$existed" ]; then kube -n "demo-$app" rollout restart deployment; fi
  for deployment in $(kube -n "demo-$app" get deployment -o name | tr -d '\r'); do
    kube -n "demo-$app" rollout status "$deployment" --timeout=300s
  done
  token=$(kube -n monitoring create token infra-intelligence-reader --duration=168h | tr -d '\r\n')
  ca=$(kube config view --raw --minify -o 'jsonpath={.clusters[0].cluster.certificate-authority-data}' | base64 -d | awk '{ sub(/\r$/, ""); printf "%s\\n", $0 }')
  printf '{"token":"%s","ca":"%s"}' "$token" "$ca" | cli register-app "$app"
  kube -n "demo-$app" get pods -o wide
  echo "Wait a few minutes, then scan: scripts/platform.sh scan 5 $app"
  echo "The access token is valid for 7 days. Run this command again to renew it."
}

remove() {
  check_app "${1:-}"
  kube delete namespace "demo-$1" --ignore-not-found
  echo "Removed $1 from the cluster. Its scans are still in the dashboard."
}

app_scenario() {
  local name=$1 app=$2 users pod; check_app "$app"
  case "$name" in baseline | load) ;; *) fail "Test apps have the scenarios baseline and load." ;; esac
  case "$app" in llm) users=llm-users ;; video) users=video-players ;; shop) users=shoppers ;; esac
  pod=$(kube -n "demo-$app" get pods -l "app=$users" --field-selector=status.phase=Running -o 'jsonpath={.items[0].metadata.name}' | tr -d '\r')
  kube -n "demo-$app" exec "$pod" -- python -c "import urllib.request as u; print(u.urlopen(u.Request('http://127.0.0.1:8080/scenario?name=$name', method='POST'), timeout=30).read().decode())"
}

scenario() {
  local replicas=2 name=$1 pod
  if [ "$name" = replicas ]; then replicas=1; name=baseline; fi
  kube -n demo scale deployment/inference-engine --replicas="$replicas"
  kube -n demo rollout status deployment/inference-engine --timeout=120s
  # Pods that are shutting down still count as running, so leave them out.
  for pod in $(kube -n demo get pods -l 'app in (inference-engine, loadgen)' --field-selector=status.phase=Running -o 'go-template={{range .items}}{{if not .metadata.deletionTimestamp}}{{println .metadata.name}}{{end}}{{end}}' | tr -d '\r'); do
    kube -n demo exec "$pod" -- python -c "import urllib.request as u; print(u.urlopen(u.Request('http://127.0.0.1:8080/scenario?name=$name', method='POST'), timeout=30).read().decode())"
  done
}

scenario() {
  local name=${1:-} target=${2:-compose}
  if [ "$target" != compose ]; then app_scenario "$name" "$target"; return; fi
  case " $SCENARIOS " in *" $name "*) [ -n "$name" ] || fail "Choose a scenario: $SCENARIOS" ;; *) fail "Choose a scenario: $SCENARIOS" ;; esac
  if [ "$name" = replicas ]; then
    cli scenario baseline
    compose --profile demo stop inference-engine-2
    echo "One of two inference instances is stopped. Use the scenario \"baseline\" to restore it."
  else
    compose --profile demo up -d --no-recreate --wait inference-engine-2
    cli scenario "$name"
  fi
}

clean() {
  if [ "${1:-}" != "--yes" ]; then
    read -r -p "This deletes the platform's containers, its database with all scans, and the kind cluster '$CLUSTER'. Continue? [y/N] " answer
    [ "$answer" = y ] || [ "$answer" = Y ] || { echo "Nothing was removed."; exit 0; }
  fi
  [ -f .env ] || init >/dev/null
  compose --profile demo --profile logs --profile tools down --volumes --remove-orphans
  if [ -n "$(docker ps -aq --filter "name=^${CLUSTER}-control-plane$")" ]; then
    "$(kind_bin)" delete cluster --name "$CLUSTER" --kubeconfig "$KUBECONFIG_FILE"
  fi
  rm -f "$KUBECONFIG_FILE"
  echo "Removed. Your .env and the built images are kept."
}

command=${1:-help}; shift || true
case "$command" in
  init) init ;;
  up) up ;;
  demo) demo "$@" ;;
  kind) kind_cluster ;;
  deploy) deploy "$@" ;;
  remove) remove "$@" ;;
  scenario) scenario "$@" ;;
  scan) cli scan --minutes "${1:-5}" --target "${2:-compose}" ;;
  report) cli report ;;
  status) compose --profile demo --profile logs ps --all ;;
  stop)
    compose --profile demo --profile logs stop
    if cluster_running; then cluster_nodes -q | xargs docker stop >/dev/null; fi ;;
  clean) clean "$@" ;;
  *) usage ;;
esac
