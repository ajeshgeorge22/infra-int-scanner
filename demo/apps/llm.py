"""LLM app: a gateway that streams answers from the real model in demo/llm, and users who ask short questions."""

from __future__ import annotations

import json
import os
import random
import time
import urllib.request
from typing import Any

from common import BUCKETS, SERVICE, Histogram, Reply, call, generate_load, log, serve, text

MODEL_URL = os.environ.get("MODEL_URL", "http://llm-server:8080")
GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://llm-gateway:8080")
MAX_TOKENS = 24
QUESTIONS = (
    "What is a Kubernetes node?",
    "Name three causes of high latency.",
    "What does a load balancer do?",
    "Why do services need health checks?",
    "What is a memory limit?",
    "Explain caching in one sentence.",
)

if SERVICE == "llm-gateway":
    TTFT = Histogram("llm_time_to_first_token_seconds", "Time to first token", buckets=BUCKETS)
    DURATION = Histogram(
        "llm_inference_duration_seconds", "Time until the answer is complete", buckets=BUCKETS
    )


def ask(path: str, query: dict[str, str], _: Any) -> Reply | None:
    if path != "/ask":
        return None
    question = query.get("q", "")[:500]
    if not question:
        return text(400, "use /ask?q=")
    answer: list[str] = []
    started = time.perf_counter()

    def read(response: Any) -> None:
        for raw in response:
            line = raw.decode().strip()
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            choices = json.loads(line[6:]).get("choices") or [{}]
            if word := choices[0].get("delta", {}).get("content"):
                if not answer:
                    TTFT.observe(time.perf_counter() - started)
                answer.append(word)

    body = {"messages": [{"role": "user", "content": question}], "max_tokens": MAX_TOKENS, "stream": True}
    status, _ = call("llm-server", f"{MODEL_URL}/v1/chat/completions", body, 30, read)
    if status != 200:
        return text(status, "The model is not available.")
    if not answer:
        log("error", "The model returned an empty answer", upstream="llm-server")
        return text(502, "The model returned an empty answer.")
    DURATION.observe(time.perf_counter() - started)
    return text(200, "".join(answer))


def user() -> None:
    question = urllib.request.quote(random.choice(QUESTIONS))  # noqa: S311
    urllib.request.urlopen(f"{GATEWAY_URL}/ask?q={question}", timeout=40).close()  # noqa: S310


if SERVICE == "llm-users":
    generate_load(user, rate=0.2, heavy_rate=2, most_pending=16)
    serve()
else:
    serve(ask)
