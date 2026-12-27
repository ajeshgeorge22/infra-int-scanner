"""Log normalization shared by Elasticsearch, Splunk and Kubernetes.

Raw lines are reduced to counts, message templates and one redacted sample per template,
so full logs are never stored or passed on.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from app.models.domain import EvidenceItem, Provenance
from app.security import redact

MAX_MESSAGE = 1000
MAX_TEMPLATES = 8


@dataclass
class LogRecord:
    timestamp: datetime
    service: str
    level: str
    message: str


# First match wins, so more specific symptoms come first.
SYMPTOMS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "deployment_failure",
        re.compile(
            r"imagepull|errimage|failed to pull image|rollout.*fail|progressdeadline|migration failed|createcontainer.*error",
            re.I,
        ),
    ),
    (
        "resource_exhaustion",
        re.compile(
            r"out of memory|oom|cannot allocate memory|memory pressure|no space left|too many open files"
            r"|queue (?:is )?full|pool (?:is )?exhausted|throttl|resource exhausted|evicted",
            re.I,
        ),
    ),
    (
        "crash",
        re.compile(
            r"panic:|segfault|segmentation fault|core dumped|fatal|back-?off restarting|crashloop"
            r"|unhandled exception|exited with code [1-9]",
            re.I,
        ),
    ),
    ("timeout", re.compile(r"time[d]?[ -]?out|deadline exceeded", re.I)),
    (
        "dependency_failure",
        re.compile(
            r"connection (?:refused|reset)|econnrefused|no route to host|upstream.*(?:fail|error|unavailable)"
            r"|service unavailable|bad gateway|could not connect|dns.*fail|name resolution",
            re.I,
        ),
    ),
)

_LEVELS = {
    "warn": "warning",
    "err": "error",
    "critical": "error",
    "fatal": "error",
    "severe": "error",
    "alert": "error",
    "emergency": "error",
}
_LEVEL_IN_TEXT = re.compile(r"\b(debug|info|warn(?:ing)?|error|err|fatal|critical|severe)\b", re.I)
_VARIABLES = re.compile(
    r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|\b0x[0-9a-f]+\b|\b[0-9a-f]{12,}\b|\d+(?:\.\d+)*",
    re.I,
)


def normalize_level(level: str | None, message: str = "") -> str:
    value = str(level or "").strip().lower()
    if not value:
        match = _LEVEL_IN_TEXT.search(message[:200])
        value = match.group(1).lower() if match else "info"
    return _LEVELS.get(value, value)


def parse_timestamp(value: Any, default: datetime) -> datetime:
    if isinstance(value, int | float):
        return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, UTC)
    try:
        # Kubernetes emits nanoseconds; datetime accepts at most microseconds.
        text = re.sub(r"(\.\d{6})\d+", r"\1", str(value)).replace("Z", "+00:00")
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return default
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def classify(record: LogRecord) -> str | None:
    if record.level not in ("error", "warning"):
        return None
    for name, pattern in SYMPTOMS:
        if pattern.search(record.message):
            return name
    return "application_error" if record.level == "error" else None


def summarize_logs(
    records: Iterable[LogRecord], *, start: datetime, end: datetime, provenance: Provenance, truncated: bool
) -> list[EvidenceItem]:
    by_service: dict[str, list[LogRecord]] = defaultdict(list)
    for record in records:
        record.message = record.message[:MAX_MESSAGE]
        by_service[record.service].append(record)

    minutes = max(1.0, (end - start).total_seconds() / 60)
    items: list[EvidenceItem] = []
    for service, entries in sorted(by_service.items()):
        entries.sort(key=lambda r: r.timestamp)
        levels = Counter(r.level for r in entries)
        symptoms: dict[str, dict[str, Any]] = {}
        templates: dict[str, dict[str, Any]] = {}
        for record in entries:
            symptom = classify(record)
            if symptom is None:
                continue
            ts = record.timestamp.isoformat()
            entry = symptoms.setdefault(symptom, {"count": 0, "first_seen": ts, "last_seen": ts})
            entry["count"] += 1
            entry["last_seen"] = ts
            message = redact(record.message)
            template = _VARIABLES.sub("#", message)[:300]
            known = templates.setdefault(
                template,
                {"symptom": symptom, "count": 0, "sample": message[:300], "first_seen": ts, "last_seen": ts},
            )
            known["count"] += 1
            known["last_seen"] = ts
        for entry in symptoms.values():
            entry["per_minute"] = round(entry["count"] / minutes, 3)
        errors = levels.get("error", 0)
        assumptions = ["Symptoms are matched by message patterns and can misclassify unusual wording."]
        if truncated:
            assumptions.append("The result limit was reached, so counts are lower bounds.")
        items.append(
            EvidenceItem(
                kind="log_summary",
                resource=service,
                title=f"Log summary for {service}",
                metric="log_error_rate",
                unit="errors/min",
                value=round(errors / minutes, 3),
                data={
                    "records": len(entries),
                    "levels": dict(levels),
                    "symptoms": symptoms,
                    "templates": sorted(
                        ({"template": t, **v} for t, v in templates.items()), key=lambda x: -x["count"]
                    )[:MAX_TEMPLATES],
                    "truncated": truncated,
                    "window_minutes": round(minutes, 1),
                },
                observed_at=entries[-1].timestamp,
                window_start=start,
                window_end=end,
                provenance=provenance.model_copy(update={"assumptions": assumptions}),
            )
        )
    return items
