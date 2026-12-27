"""Fixture telemetry server: one process that imitates Prometheus, Grafana, Elasticsearch, Splunk and Kubernetes.

Used by automated tests and by demos without Docker. Every response carries the X-Telemetry-Fixture header, which the
platform records, so results built on this data are always labelled as fixture data.

    python demo/fixtures/server.py --port 9900 --scenario baseline
    curl -X POST "http://127.0.0.1:9900/__scenario?name=degraded"
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import sys
import time
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).parent))
import data

SCENARIOS = ("baseline", "degraded")


class FixtureServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int = 0, scenario: str = "baseline", token: str | None = None) -> None:
        super().__init__(("127.0.0.1", port), Handler)
        self.scenario = scenario
        self.token = token  # When set, requests need "Authorization: Bearer <token>".
        self.delay = 0.0
        self.fail_paths: dict[str, int] = {}  # Path prefix to HTTP status, for failure tests.
        self.requests: list[tuple[str, str]] = []

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"


class Handler(BaseHTTPRequestHandler):
    server: FixtureServer
    protocol_version = "HTTP/1.1"

    def handle(self) -> None:
        with contextlib.suppress(ConnectionError):
            super().handle()

    def log_message(self, *_: object) -> None:
        return

    def reply(self, body: object, status: int = 200) -> None:
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("X-Telemetry-Fixture", "true")
        self.end_headers()
        with contextlib.suppress(ConnectionError):  # The client gave up, as timeout tests do on purpose.
            self.wfile.write(raw)

    def do_GET(self) -> None:
        self.route()

    def do_POST(self) -> None:
        self.route()

    def route(self) -> None:
        parts = urlsplit(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode() if length else ""
        params = {k: v[-1] for k, v in parse_qs(parts.query).items()}
        path, server = parts.path, self.server
        server.requests.append((self.command, path))
        if path == "/__scenario":
            if params.get("name") not in SCENARIOS:
                return self.reply({"error": f"name must be one of {SCENARIOS}"}, 400)
            server.scenario = params["name"]
            return self.reply({"scenario": server.scenario})
        if server.delay:
            time.sleep(server.delay)
        if server.token and self.headers.get("Authorization") != f"Bearer {server.token}":
            return self.reply({"message": "Unauthorized"}, 401)
        for prefix, status in server.fail_paths.items():
            if path.startswith(prefix):
                return self.reply({"message": "injected failure"}, status)
        now = datetime.now(UTC)
        if path in ("/api/v1/query", "/api/v1/query_range"):
            return self.reply(
                {
                    "status": "success",
                    "data": {"resultType": "matrix", "result": self.prometheus(path, params)},
                }
            )
        if path == "/api/health":
            return self.reply({"database": "ok", "version": "12.1.1"})
        if path == "/api/search":
            return self.reply(data.GRAFANA)
        if path.endswith("/_count"):
            return self.reply({"count": len(data.logs(server.scenario, now))})
        if path.endswith("/_search"):
            return self.reply(self.elasticsearch(json.loads(body), now))
        if path == "/services/server/info":
            return self.reply({"entry": [{"content": {"version": "10.0.0"}}]})
        if path == "/services/search/v2/jobs/export":
            return self.reply(self.splunk({k: v[-1] for k, v in parse_qs(body).items()}, now))
        kube = data.kubernetes(server.scenario, now)
        if path in kube:
            return self.reply({"kind": "List", "metadata": {}, "items": kube[path]})
        if path.endswith("/log"):
            return self.pod_log(path.split("/")[-2], now)
        return self.reply({"message": "not found"}, 404)

    def prometheus(self, path: str, params: dict[str, str]) -> list[dict]:
        query = params.get("query", "")
        series = next((s for needles, s in data.PROMETHEUS if all(n in query for n in needles)), [])
        if path.endswith("/query"):
            return [
                {"metric": s["labels"], "value": [time.time(), str(s[self.server.scenario][1])]}
                for s in series
            ]
        start, end, step = float(params["start"]), float(params["end"]), float(params["step"])
        count = int((end - start) // step) + 1
        result = []
        for s in series:
            first, last = s[self.server.scenario]
            values = []
            for i in range(count):
                position = i / max(1, count - 1)
                value = first + (last - first) * position
                if first != last or not float(first).is_integer():
                    value *= 1 + 0.02 * math.sin(i)  # A small repeatable ripple.
                elif first == last:
                    value = first
                if "(up{" in query:
                    value = first if position < 0.6 else last  # Instance counts change in steps.
                values.append([start + i * step, repr(value)])
            result.append({"metric": s["labels"], "values": values})
        return result

    def elasticsearch(self, body: dict, now: datetime) -> dict:
        entries = data.logs(self.server.scenario, now)[::-1]
        size = body.get("size", 10)
        return {
            "hits": {
                "total": {"value": len(entries), "relation": "eq"},
                "hits": [
                    {
                        "_source": {
                            "@timestamp": e["ts"].isoformat(),
                            "service": {"name": e["service"]},
                            "log.level": e["level"],
                            "message": e["message"],
                        }
                    }
                    for e in entries[:size]
                ],
            }
        }

    def splunk(self, form: dict[str, str], now: datetime) -> bytes:
        if "index=" not in form.get("search", ""):
            return json.dumps({"messages": [{"type": "FATAL", "text": "missing index"}]}).encode()
        rows = [
            {
                "preview": False,
                "result": {
                    "_time": e["ts"].isoformat(),
                    "_raw": e["message"],
                    "service": e["service"],
                    "level": e["level"],
                },
            }
            for e in data.logs(self.server.scenario, now)[::-1]
        ]
        return "\n".join(json.dumps(r) for r in rows).encode()

    def pod_log(self, pod: str, now: datetime) -> None:
        lines = [
            f"{e['ts'].strftime('%Y-%m-%dT%H:%M:%S.%f')}000Z "
            + json.dumps({"level": e["level"], "message": e["message"]})
            for e in data.logs(self.server.scenario, now)
            if pod.startswith(e["service"])
        ]
        self.reply("\n".join(lines).encode())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=9900)
    parser.add_argument("--scenario", choices=SCENARIOS, default="baseline")
    args = parser.parse_args()
    server = FixtureServer(args.port, args.scenario)
    print(f"Fixture telemetry ({args.scenario}) on {server.url}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()


if __name__ == "__main__":
    main()
