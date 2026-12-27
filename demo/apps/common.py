"""What all test apps share: an HTTP server with metrics, JSON logs, measured calls to other services and load."""

from __future__ import annotations

import json
import os
import random
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

SERVICE = os.environ["SERVICE_NAME"]
BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1, 1.5, 2, 3, 5, 8, 12, 20)
LOAD_MAX_SECONDS = 1800  # Extra load ends by itself.

REQUESTS = Counter("http_requests_total", "Requests by response status", ["status"])
LATENCY = Histogram("http_request_duration_seconds", "Time to answer a request", buckets=BUCKETS)
IN_PROGRESS = Gauge("app_requests_in_progress", "Requests being handled")
UPSTREAM_LATENCY = Histogram(
    "upstream_request_duration_seconds", "Time a dependency takes", ["upstream"], buckets=BUCKETS
)
UPSTREAM_ERRORS = Counter("upstream_connection_errors_total", "Failed calls to a dependency", ["upstream"])

stopping = threading.Event()
_load: dict[str, float] = {"until": 0}
Reply = tuple[int, bytes, str]


def log(level: str, message: str, **fields: Any) -> None:
    record = {"@timestamp": datetime.now(UTC).isoformat(), "log.level": level, "service.name": SERVICE}
    sys.stdout.write(json.dumps({**record, "message": message, **fields}) + "\n")
    sys.stdout.flush()


def heavy() -> bool:
    """Whether someone asked for extra load. It ends by itself."""
    return time.time() < _load["until"]


def text(status: int, body: str) -> Reply:
    return status, body.encode(), "text/plain; charset=utf-8"


def as_json(status: int, body: Any) -> Reply:
    return status, json.dumps(body).encode(), "application/json"


def call(
    upstream: str,
    url: str,
    body: Any = None,
    timeout: float = 5,
    read: Callable[[Any], Any] = lambda response: response.read(),
) -> tuple[int, Any]:
    """Call another service and measure it. Returns the status and what `read` made of the answer."""
    data = None if body is None else json.dumps(body).encode()
    request = urllib.request.Request(url, data, {"Content-Type": "application/json"})  # noqa: S310
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return response.status, read(response)
    except urllib.error.HTTPError as exc:
        with exc:
            return exc.code, exc.read()
    except OSError as exc:
        UPSTREAM_ERRORS.labels(upstream).inc()
        late = isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError)
        reason = "timed out" if late else "connection refused or reset"
        log("error", f"Request to {upstream} failed: {reason}", upstream=upstream)
        return (504 if late else 503), None
    finally:
        UPSTREAM_LATENCY.labels(upstream).observe(time.perf_counter() - started)


def serve(route: Callable[[str, dict[str, str], Any], Reply | None] | None = None) -> None:
    """Run until SIGTERM. `route` gets path, query and JSON body, and returns None for unknown paths."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 40

        def reply(self, status: int, body: bytes, kind: str = "text/plain") -> None:
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def handle_request(self) -> None:
            parts = urlsplit(self.path)
            query = {k: v[-1] for k, v in parse_qs(parts.query).items()}
            size = min(int(self.headers.get("Content-Length") or 0), 100_000)
            raw = self.rfile.read(size) if size else b""
            if parts.path == "/metrics":
                return self.reply(200, generate_latest(), CONTENT_TYPE_LATEST)
            if parts.path in ("/healthz", "/livez"):
                return self.reply(503 if stopping.is_set() and parts.path == "/healthz" else 200, b"ok")
            if parts.path == "/scenario" and self.command == "POST":
                _load["until"] = time.time() + LOAD_MAX_SECONDS if query.get("name") == "load" else 0
                return self.reply(200, b"load is on" if heavy() else b"baseline")
            started = time.perf_counter()
            with IN_PROGRESS.track_inprogress():
                try:
                    answer = route(parts.path, query, json.loads(raw) if raw else None) if route else None
                except Exception as exc:  # One bad request must not look like silence.
                    log("error", f"Unhandled {type(exc).__name__} while answering {parts.path}")
                    answer = text(500, "internal error")
            if answer is None:
                return self.reply(404, b"not found")
            LATENCY.observe(time.perf_counter() - started)
            REQUESTS.labels(str(answer[0])).inc()
            with suppress(ConnectionError):  # The caller gave up waiting.
                self.reply(*answer)
            return None

        do_GET = do_POST = handle_request

        def log_message(self, *_: Any) -> None:
            """Requests are counted in metrics, not logged one by one."""

    server = ThreadingHTTPServer(("0.0.0.0", 8080), Handler)  # noqa: S104
    server.daemon_threads = True

    def stop(*_: Any) -> None:
        stopping.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    log("info", f"{SERVICE} is ready.")
    server.serve_forever()


def generate_load(action: Callable[[], Any], rate: float, heavy_rate: float, most_pending: int) -> None:
    """Start `action` at random moments, whether or not earlier ones have finished, like real users do."""
    pending = threading.BoundedSemaphore(most_pending)

    def one() -> None:
        try:
            action()
        except OSError:
            pass  # The services count and log their own failures.
        finally:
            pending.release()

    def loop() -> None:
        while not stopping.is_set():
            if pending.acquire(blocking=False):
                threading.Thread(target=one, daemon=True).start()
            stopping.wait(random.expovariate(heavy_rate if heavy() else rate))

    threading.Thread(target=loop, daemon=True).start()
