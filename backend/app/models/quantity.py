"""Resource quantities, and counts in words."""

from __future__ import annotations

import re
from typing import Any


def plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


_SUFFIX = {
    "": 1,
    "k": 1e3,
    "m": 1e6,
    "g": 1e9,
    "t": 1e12,
    "p": 1e15,
    "ki": 2**10,
    "mi": 2**20,
    "gi": 2**30,
    "ti": 2**40,
    "pi": 2**50,
    "kb": 2**10,
    "mb": 2**20,
    "gb": 2**30,
    "b": 1,
}


def parse_cpu(value: Any) -> float | None:
    """CPU in cores: "250m" -> 0.25."""
    text = str(value).strip() if value is not None else ""
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([num]?)", text)
    if not match:
        return None
    return float(match.group(1)) * {"": 1, "m": 1e-3, "u": 1e-6, "n": 1e-9}[match.group(2)]


def parse_bytes(value: Any) -> float | None:
    """Memory in bytes: "256Mi" -> 268435456. A lowercase "m" in Kubernetes means milli-bytes."""
    text = str(value).strip() if value is not None else ""
    match = re.fullmatch(r"(\d+(?:\.\d+)?)([A-Za-z]*)", text)
    if not match:
        return None
    if match.group(2) == "m":
        return float(match.group(1)) / 1000
    factor = _SUFFIX.get(match.group(2).lower())
    return None if factor is None else float(match.group(1)) * factor


def parse_compose_bytes(value: Any) -> float | None:
    """Compose uses "m" for mebibytes and "g" for gibibytes."""
    text = str(value).strip().lower() if value is not None else ""
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(b|k|kb|m|mb|g|gb)?", text)
    if not match:
        return None
    factor = {"b": 1, "k": 2**10, "m": 2**20, "g": 2**30}[(match.group(2) or "b")[0]]
    return float(match.group(1)) * factor
