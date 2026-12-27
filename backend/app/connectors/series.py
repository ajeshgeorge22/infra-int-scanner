"""Deterministic statistics over time series. No LLM is ever used for numbers."""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

Point = tuple[float, float]


def percentile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * q
    low = math.floor(pos)
    high = math.ceil(pos)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def clean(points: Sequence[Sequence[Any]]) -> list[Point]:
    result: list[Point] = []
    for ts, raw in points:
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            result.append((float(ts), value))
    return result


def downsample(points: list[Point], limit: int = 120) -> list[Point]:
    """Bucket means, so charts stay faithful to the shape. Stats use the full series."""
    if len(points) <= limit:
        return points
    size = len(points) / limit
    result = []
    for i in range(limit):
        bucket = points[int(i * size) : int((i + 1) * size)]
        result.append((bucket[-1][0], sum(v for _, v in bucket) / len(bucket)))
    return result


def summarize(points: list[Point], expected_samples: int) -> dict[str, float | int]:
    values = [v for _, v in points]
    third = max(1, len(values) // 3)
    return {
        "samples": len(values),
        "expected_samples": expected_samples,
        "coverage": round(min(1.0, len(values) / max(1, expected_samples)), 3),
        "avg": sum(values) / len(values),
        "min": min(values),
        "max": max(values),
        "p95": percentile(values, 0.95),
        "last": values[-1],
        "early_avg": sum(values[:third]) / third,
        "recent_avg": sum(values[-third:]) / third,
    }
