"""Sets up and drives the demo through the public API. Runs in the "cli" container, see scripts/platform.*"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

API = os.environ.get("API_URL", "http://backend:8000")
DASHBOARD = os.environ.get("DASHBOARD_URL", "http://localhost:3080")
ELASTICSEARCH = "http://elasticsearch:9200"
ENVIRONMENTS = {
    "compose": "Local demo (Compose)",
    "llm": "LLM app (Kubernetes)",
    "video": "Video streaming app (Kubernetes)",
    "shop": "Microservice shop (Kubernetes)",
}
APPS = [target for target in ENVIRONMENTS if target != "compose"]
BLUEPRINTS = {"compose": Path("/blueprints/kubernetes-inference-platform.yaml")} | {
    app: Path(f"/apps/{app}.yaml") for app in APPS
}
WORKLOADS = ("inference-engine-1", "inference-engine-2", "video-edge", "loadgen")


def http(method: str, url: str, body: Any = None, headers: dict[str, str] | None = None) -> Any:
    data = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
    request = urllib.request.Request(  # noqa: S310  Addresses are fixed or set by the operator.
        url, data, {"Content-Type": "application/json", **(headers or {})}, method=method
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            raw = response.read()
            is_json = "json" in response.headers.get("Content-Type", "")
            return json.loads(raw) if is_json and raw else raw.decode()
    except urllib.error.HTTPError as exc:
        text = exc.read().decode(errors="replace")
        try:
            text = json.loads(text)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            text = text[:300]
        raise SystemExit(f"{method} {url} failed (HTTP {exc.code}): {text}") from None
    except OSError as exc:
        raise SystemExit(f"Cannot reach {url}: {exc}. Is it running?") from None


def api(method: str, path: str, body: Any = None) -> Any:
    return http(method, f"{API}/api/v1{path}", body)


def find_environment(target: str) -> dict[str, Any] | None:
    return next((e for e in api("GET", "/environments") if e["name"] == ENVIRONMENTS[target]), None)


def blueprint_name(target: str) -> str:
    return BLUEPRINTS[target].name if target == "compose" else f"{target}-app.yaml"


def register(target: str, sources: list[dict[str, Any]], policy: dict[str, Any] | None = None) -> None:
    """Create or update the demo environment and its connections. Running it again changes nothing else."""
    environment = find_environment(target) or api(
        "POST",
        "/environments",
        {"name": ENVIRONMENTS[target], "description": "Workloads created by the demo scripts."},
    )
    if policy and not environment["policy_overrides"]:
        body = {
            "name": environment["name"],
            "description": environment["description"],
            "policy_overrides": policy,
        }
        api("PUT", f"/environments/{environment['id']}", body)
    existing = {c["name"]: c for c in api("GET", "/connections") if c["environment_id"] == environment["id"]}
    for source in sources:
        if found := existing.get(source["name"]):
            body = {k: source[k] for k in ("config", "secrets") if k in source}
            connection = api("PATCH", f"/connections/{found['id']}", body)
        else:
            connection = api("POST", "/connections", {"environment_id": environment["id"], **source})
        result = api("POST", f"/connections/{connection['id']}/test")
        print(f"{source['name']}: {result['message']}")
        if not result["ok"]:
            raise SystemExit("A demo connection does not work, see the message above.")
    # The file may have changed since the last run. Old reports do not need the stored copy.
    name = blueprint_name(target)
    for old in api("GET", "/blueprints"):
        if old["filename"] == name:
            api("DELETE", f"/blueprints/{old['id']}")
    boundary = uuid.uuid4().hex
    part = f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n\r\n'
    body = part.encode() + BLUEPRINTS[target].read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    http(
        "POST",
        f"{API}/api/v1/blueprints",
        body,
        {"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    print(f"Blueprint: uploaded {name}")


def register_compose(args: argparse.Namespace) -> None:
    sources: list[dict[str, Any]] = [
        {"name": "Prometheus", "kind": "prometheus", "config": {"url": "http://prometheus:9090"}},
        {
            "name": "Grafana",
            "kind": "grafana",
            "config": {
                "url": "http://grafana:3000",
                "public_url": os.environ.get("GRAFANA_PUBLIC_URL", "http://localhost:3180"),
                "dashboard_tag": "infra-intelligence",
            },
        },
    ]
    if args.logs:
        config = {"url": ELASTICSEARCH, "index": "demo-logs"}
        sources.append({"name": "Elasticsearch", "kind": "elasticsearch", "config": config})
    register("compose", sources)


def register_app(args: argparse.Namespace) -> None:
    """Reads the service account token and CA from standard input, so they never appear in a command line."""
    access = json.load(sys.stdin)
    node = "infra-demo-control-plane"
    register(
        args.app,
        [
            {
                "name": "Kubernetes",
                "kind": "kubernetes",
                "config": {
                    "auth": "token",
                    "api_server": f"https://{node}:6443",
                    "ca_certificate": access["ca"],
                    "namespaces": [f"demo-{args.app}"],
                    "collect_logs": True,
                },
                "secrets": {"token": access["token"]},
            },
            {
                "name": "Prometheus",
                "kind": "prometheus",
                "config": {"url": f"http://{node}:30090", "scope_selector": f'namespace="demo-{args.app}"'},
            },
        ],
        # A model writes its answer word by word on a CPU, so one second would be the wrong objective.
        {"latency_objective_by_component": {"llm-gateway": 5.0, "llm-server": 5.0}}
        if args.app == "llm"
        else None,
    )


def init_logs(_: argparse.Namespace) -> None:
    """Map the fields that are filtered and grouped on as keywords before the first log arrives."""
    keyword = {"type": "keyword"}
    mappings = {
        "properties": {
            "@timestamp": {"type": "date"},
            "log": {"properties": {"level": keyword}},
            "service": {"properties": {"name": keyword}},
            "message": {"type": "text"},
        }
    }
    template = {
        "index_patterns": ["demo-logs"],
        "template": {"settings": {"number_of_replicas": 0}, "mappings": mappings},
    }
    http("PUT", f"{ELASTICSEARCH}/_index_template/demo-logs", template)
    request = urllib.request.Request(f"{ELASTICSEARCH}/demo-logs", method="HEAD")  # noqa: S310
    try:
        urllib.request.urlopen(request, timeout=10).close()  # noqa: S310
    except urllib.error.HTTPError:
        http("PUT", f"{ELASTICSEARCH}/demo-logs", {})
    print("Elasticsearch: index demo-logs is ready")


def scenario(args: argparse.Namespace) -> None:
    for name in WORKLOADS:
        if args.skip and name in args.skip:
            continue
        http("POST", f"http://{name}:8080/scenario?name={args.name}")
    print(f"Scenario {args.name} is active. Wait a few minutes before scanning, so the time range covers it.")


def scan(args: argparse.Namespace) -> None:
    environment = find_environment(args.target)
    if not environment:
        raise SystemExit("The demo environment is not registered. Start the demo first.")
    connections = [
        c["id"]
        for c in api("GET", "/connections")
        if c["environment_id"] == environment["id"] and c["enabled"]
    ]
    blueprints = [b["id"] for b in api("GET", "/blueprints") if b["filename"] == blueprint_name(args.target)][
        :1
    ]
    body = {
        "environment_id": environment["id"],
        "connection_ids": connections,
        "blueprint_ids": blueprints,
        "time_range_minutes": args.minutes,
    }
    scan_id = api("POST", "/scans", body)["id"]
    seen = 0
    while True:
        detail = api("GET", f"/scans/{scan_id}")
        for event in detail["events"][seen:]:
            print(f"  {event['message']}", flush=True)
        seen = len(detail["events"])
        if detail["status"] not in ("queued", "running"):
            break
        time.sleep(1)
    counts = ", ".join(f"{n} {p}" for p, n in detail["finding_counts"].items() if n) or "no findings"
    print(f"Scan {scan_id}: {detail['status']}, health {detail['health']}, {counts}")
    print(f"Report: {DASHBOARD}/reports?scan={scan_id}")
    if not detail["has_report"]:
        raise SystemExit(detail["error"] or "The scan produced no report.")


def report(args: argparse.Namespace) -> None:
    scan_id = args.scan
    if not scan_id:
        done = [s for s in api("GET", "/scans?limit=50")["items"] if s["has_report"]]
        if not done:
            raise SystemExit("There is no finished scan yet.")
        scan_id = done[0]["id"]
    sys.stdout.write(http("GET", f"{API}/api/v1/scans/{scan_id}/report?format=markdown"))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)

    def command(name: str, function: Any) -> argparse.ArgumentParser:
        sub = commands.add_parser(name)
        sub.set_defaults(run=function)
        return sub

    command("register-compose", register_compose).add_argument("--logs", action="store_true")
    command("register-app", register_app).add_argument("app", choices=APPS)
    command("init-logs", init_logs)
    switch = command("scenario", scenario)
    switch.add_argument("name")
    switch.add_argument("--skip", nargs="*")
    run = command("scan", scan)
    run.add_argument("--target", choices=ENVIRONMENTS, default="compose")
    run.add_argument("--minutes", type=int, default=5)
    command("report", report).add_argument("--scan")
    args = parser.parse_args()
    args.run(args)


if __name__ == "__main__":
    main()
