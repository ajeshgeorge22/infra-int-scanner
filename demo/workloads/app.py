"""Demo workloads: a chat gateway, an inference engine, a store, a video edge and a load generator.

One program, chosen by ROLE. The work is synthetic but real: the inference engine spends CPU time, allocates memory
and has a limited number of worker threads, so latency, saturation and queues arise from load instead of being
written into metrics. Nothing here is a language model and no GPU is simulated. Real apps are in demo/apps.

Safety limits: CPU time per request, extra memory, queue length and load are all capped in LIMITS, and every
scenario except "baseline" ends by itself after SCENARIO_MAX_SECONDS.
"""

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
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

ROLE = os.environ.get("ROLE", "inference")
SERVICE = os.environ.get("SERVICE_NAME", {"gateway": "chat-gateway", "inference": "inference-engine", "store": "vector-store", "video": "video-edge"}.get(ROLE, ROLE))  # fmt: skip
UPSTREAMS = {
    name: url
    for name, url in (
        ("inference-engine", os.environ.get("UPSTREAM_URL", "")),
        ("vector-store", os.environ.get("STORE_URL", "")),
    )
    if url
}
LOG_URL = os.environ.get("ELASTICSEARCH_URL", "").rstrip("/")
SCENARIO_MAX_SECONDS = float(os.environ.get("SCENARIO_MAX_SECONDS", "1800"))
UPSTREAM_TIMEOUT = 8.0
WORKERS = 4
LIMITS = {"cpu_ms": 400.0, "memory_mb": 256, "memory_share": 0.9, "queue": 40, "rate": 12.0}


@dataclass(frozen=True)
class Scenario:
    """What changes in each role. Unlisted effects stay at their baseline."""

    cpu_ms: float = 25  # CPU time per inference request
    memory_share: float = 0.0  # share of the container memory limit to fill
    delay_ms: float = 40  # time an inference waits without using CPU, like network or accelerator time
    error_ratio: float = 0.0
    rate: float = 4.0  # requests per second from the load generator
    rebuffer: float = 0.002  # share of watch time spent rebuffering


SCENARIOS = {
    "baseline": Scenario(),
    "latency": Scenario(delay_ms=1500),
    "cpu": Scenario(cpu_ms=300, rate=6),
    "memory": Scenario(memory_share=0.88),
    "errors": Scenario(error_ratio=0.15),
    "queue": Scenario(delay_ms=900, rate=9),
    "degraded": Scenario(cpu_ms=130, memory_share=0.8, delay_ms=500, error_ratio=0.06, rate=5, rebuffer=0.06),
}

state: dict[str, Any] = {"name": "baseline", "until": None}
held: list[bytearray] = []
stopping = threading.Event()
lock = threading.Lock()


def cgroup(name: str) -> str:
    with suppress(OSError), open(f"/sys/fs/cgroup/{name}", encoding="ascii") as f:
        return f.read().strip()
    return ""


def cpu_limit() -> float:
    quota, _, period = cgroup("cpu.max").partition(" ")
    return int(quota) / int(period) if quota.isdigit() and period else float(os.cpu_count() or 1)


BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.5, 0.75, 1, 1.5, 2, 3, 5, 8, 12)
REQUESTS = Counter("http_requests_total", "Requests by response status", ["status"])
LATENCY = Histogram("http_request_duration_seconds", "Time to answer a request", buckets=BUCKETS)
IN_PROGRESS = Gauge("app_requests_in_progress", "Requests being handled")
RECEIVED = Counter("app_network_receive_bytes_total", "Request bytes received, bodies and headers estimated")
SENT = Counter("app_network_transmit_bytes_total", "Response bytes sent")
Gauge("app_cpu_limit_cores", "CPU limit of this container").set(cpu_limit())
if (limit := cgroup("memory.max")).isdigit():
    Gauge("app_memory_limit_bytes", "Memory limit of this container").set(int(limit))

if ROLE == "gateway":
    UPSTREAM_LATENCY = Histogram("upstream_request_duration_seconds", "Time a dependency takes", ["upstream"], buckets=BUCKETS)  # fmt: skip
    UPSTREAM_ERRORS = Counter(
        "upstream_connection_errors_total", "Failed calls to a dependency", ["upstream"]
    )
if ROLE == "inference":
    TTFT = Histogram("llm_time_to_first_token_seconds", "Time to first token", buckets=BUCKETS)
    QUEUE = Gauge("app_queue_depth", "Requests waiting for a worker")
    INFERENCE = Histogram("llm_inference_duration_seconds", "Time spent generating", buckets=BUCKETS)
    TOKENS = Counter("llm_generated_tokens_total", "Synthetic tokens generated")
    BATCH = Gauge("llm_batch_size", "Requests being generated together")
    slots = threading.BoundedSemaphore(WORKERS)
elif ROLE == "video":
    STARTUP = Histogram("stream_startup_delay_seconds", "Delay before playback starts", buckets=BUCKETS)
    SEGMENT = Histogram("stream_segment_delivery_seconds", "Time to deliver a video segment", buckets=BUCKETS)
    REBUFFER = Counter("stream_rebuffer_seconds_total", "Time viewers waited during playback")
    WATCH = Counter("stream_watch_seconds_total", "Time viewers watched")
    STARTS = Counter("stream_playback_starts_total", "Playbacks started")
    PLAYBACK_ERRORS = Counter("stream_playback_errors_total", "Playbacks that failed")
    CDN = Counter("cdn_bytes_total", "Bytes delivered to viewers")
    SESSIONS = Gauge("stream_active_sessions", "Active viewers")


def ship_log(record: dict[str, Any]) -> None:
    request = urllib.request.Request(  # noqa: S310  The address comes from the operator, not from a request.
        f"{LOG_URL}/demo-logs/_doc", json.dumps(record).encode(), {"Content-Type": "application/json"}
    )
    with suppress(OSError):
        urllib.request.urlopen(request, timeout=2).close()  # noqa: S310


def log(level: str, message: str, **fields: Any) -> None:
    record = {
        "@timestamp": datetime.now(UTC).isoformat(),
        "log.level": level,
        "service.name": SERVICE,
        "message": message,
        **fields,
    }
    sys.stdout.write(json.dumps(record) + "\n")  # One write, so lines of parallel requests do not mix.
    sys.stdout.flush()
    if LOG_URL and level in ("warning", "error"):
        threading.Thread(target=ship_log, args=(record,), daemon=True).start()


def current() -> Scenario:
    with lock:
        if state["until"] and time.time() > state["until"]:
            state.update(name="baseline", until=None)
            held.clear()
            log("info", "The scenario reached its time limit, so the baseline was restored.")
        return SCENARIOS[state["name"]]


def set_scenario(name: str) -> None:
    scenario = SCENARIOS[name]
    with lock:
        state.update(name=name, until=None if name == "baseline" else time.time() + SCENARIO_MAX_SECONDS)
        held.clear()
        if ROLE == "inference":
            hold_memory(scenario.memory_share)
    log("info", f"Scenario set to {name}.")


def resident_bytes() -> int:
    with suppress(OSError), open("/proc/self/statm", encoding="ascii") as f:
        return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    return 0


def hold_memory(share: float) -> None:
    """Fill memory up to a share of the container limit. Without a limit nothing is allocated."""
    limit = cgroup("memory.max")
    if not share or not limit.isdigit():
        return
    wanted = int(limit) * min(share, LIMITS["memory_share"]) - resident_bytes()
    for _ in range(max(0, min(int(wanted / 2**20), int(LIMITS["memory_mb"])))):
        held.append(bytearray(os.urandom(1024) * 1024))  # Random bytes, so the pages are really used.


def burn_cpu(milliseconds: float) -> None:
    """Use this much CPU time. Thread time is measured, so a throttled container takes longer to finish."""
    end = time.thread_time() + min(milliseconds, LIMITS["cpu_ms"]) / 1000
    value = 1.0
    while time.thread_time() < end:
        for _ in range(500):
            value = (value * 1.000001) % 1000


def call(name: str, url: str) -> int:
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=UPSTREAM_TIMEOUT) as response:  # noqa: S310
            response.read()
            return response.status
    except urllib.error.HTTPError as exc:
        exc.close()
        return exc.code
    except OSError as exc:
        UPSTREAM_ERRORS.labels(name).inc()
        timed_out = isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError)
        reason = "timed out" if timed_out else "connection refused or reset"
        log("error", f"Request to {name} failed: {reason}", upstream=name)
        return 504 if timed_out else 503
    finally:
        UPSTREAM_LATENCY.labels(name).observe(time.perf_counter() - started)


def gateway() -> tuple[int, bytes]:
    if "vector-store" in UPSTREAMS:
        call("vector-store", UPSTREAMS["vector-store"] + "/work")
    status = call("inference-engine", UPSTREAMS["inference-engine"] + "/work")
    return (
        (200, b"synthetic answer " * 60)
        if status == 200
        else (502 if status == 500 else status, b"upstream error")
    )


def inference() -> tuple[int, bytes]:
    scenario, arrived = current(), time.perf_counter()
    if QUEUE._value.get() >= LIMITS["queue"]:
        log("error", "Queue is full, request rejected: resource exhausted")
        return 503, b"queue full"
    QUEUE.inc()
    try:
        acquired = slots.acquire(timeout=UPSTREAM_TIMEOUT * 2)
    finally:
        QUEUE.dec()
    if not acquired:
        log("warning", "Request timed out while waiting for a worker")
        return 503, b"no worker"
    started = time.perf_counter()
    BATCH.inc()
    try:
        if random.random() < scenario.error_ratio:  # noqa: S311
            log("error", "Inference failed: injected demo error")
            return 500, b"inference failed"
        burn_cpu(scenario.cpu_ms * 0.3)
        time.sleep(scenario.delay_ms * random.uniform(0.8, 1.2) / 1000)  # noqa: S311
        TTFT.observe(time.perf_counter() - arrived)
        burn_cpu(scenario.cpu_ms * 0.7)
        TOKENS.inc(random.randint(60, 100))  # noqa: S311
        return 200, b"token " * 80
    finally:
        BATCH.dec()
        INFERENCE.observe(time.perf_counter() - started)
        slots.release()


def store() -> tuple[int, bytes]:
    burn_cpu(2)
    time.sleep(random.uniform(0.002, 0.008))  # noqa: S311
    return 200, b"vector " * 40


def video() -> tuple[int, bytes]:
    burn_cpu(1)
    return 200, b"segment"


HANDLERS = {"gateway": gateway, "inference": inference, "store": store, "video": video}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 30

    def reply(self, status: int, body: bytes, content_type: str = "text/plain") -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/metrics":
            current()
            return self.reply(200, generate_latest(), CONTENT_TYPE_LATEST)
        if path in ("/healthz", "/livez"):
            return self.reply(503 if stopping.is_set() and path == "/healthz" else 200, b"ok")
        if path == "/scenario":
            return self.reply(200, json.dumps({"scenario": state["name"]}).encode(), "application/json")
        if path != "/work":
            return self.reply(404, b"not found")
        started = time.perf_counter()
        RECEIVED.inc(200)
        with IN_PROGRESS.track_inprogress():
            status, body = HANDLERS[ROLE]()
        LATENCY.observe(time.perf_counter() - started)
        REQUESTS.labels(str(status)).inc()
        SENT.inc(len(body) + 150)
        with suppress(ConnectionError):  # The caller gave up waiting.
            self.reply(status, body)

    def do_POST(self) -> None:
        parts = urlsplit(self.path)
        name = parse_qs(parts.query).get("name", [""])[0]
        if parts.path != "/scenario" or name not in SCENARIOS:
            return self.reply(400, f"use /scenario?name= with one of {', '.join(SCENARIOS)}".encode())
        set_scenario(name)
        self.reply(200, json.dumps({"scenario": name}).encode(), "application/json")

    def log_message(self, *_: Any) -> None:
        """Requests are counted in metrics, not logged one by one."""


def generate_load(target: str) -> None:
    """Open-loop traffic: requests keep arriving when answers are slow, which is what makes queues grow."""
    pending = threading.BoundedSemaphore(80)

    def send() -> None:
        try:
            with suppress(OSError):
                urllib.request.urlopen(f"{target}/work", timeout=UPSTREAM_TIMEOUT * 2).close()  # noqa: S310
        finally:
            pending.release()

    while not stopping.is_set():
        if pending.acquire(blocking=False):
            threading.Thread(target=send, daemon=True).start()
        stopping.wait(random.expovariate(min(current().rate, LIMITS["rate"])))


def simulate_viewers() -> None:
    """Playback happens on viewers' devices, so the video edge reports what a player would send as telemetry."""
    while not stopping.wait(1):
        slow = current().rebuffer / SCENARIOS["baseline"].rebuffer
        viewers = 40 + random.randint(-3, 3)  # noqa: S311
        SESSIONS.set(viewers)
        WATCH.inc(viewers)
        REBUFFER.inc(viewers * current().rebuffer * random.uniform(0.7, 1.3))  # noqa: S311
        CDN.inc(viewers * 350_000)
        for _ in range(3):
            STARTS.inc()
            STARTUP.observe(random.uniform(0.5, 1.1) * (1 + slow / 10))  # noqa: S311
            SEGMENT.observe(random.uniform(0.1, 0.3) * (1 + slow / 8))  # noqa: S311
        if random.random() < current().rebuffer:  # noqa: S311
            PLAYBACK_ERRORS.inc()


def main() -> None:
    if ROLE not in {*HANDLERS, "loadgen"}:
        raise SystemExit(f"ROLE must be one of {', '.join([*HANDLERS, 'loadgen'])}")
    if ROLE == "gateway" and "inference-engine" not in UPSTREAMS:
        raise SystemExit("The gateway needs UPSTREAM_URL.")
    server = ThreadingHTTPServer(("0.0.0.0", int(os.environ.get("PORT", "8080"))), Handler)  # noqa: S104
    server.daemon_threads = True

    def stop(*_: Any) -> None:
        stopping.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    if ROLE == "loadgen":
        target = os.environ["TARGET_URL"].rstrip("/")
        threading.Thread(target=generate_load, args=(target,), daemon=True).start()
    if ROLE == "video":
        threading.Thread(target=simulate_viewers, daemon=True).start()
    log("info", f"{SERVICE} is ready.")
    server.serve_forever()


if __name__ == "__main__":
    main()
