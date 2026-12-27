"""Checks that LLM text only uses evidence refs and numbers that were in its input."""

from __future__ import annotations

import json
import re
from typing import Any

_REF = re.compile(r"\bE-\d+\b")
_NUMBER = re.compile(r"(?<![\w.\-/])\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> set[str]:
    return {m.replace(",", "").rstrip(".") for m in _NUMBER.findall(_REF.sub("", text))}


def _decimals(text: str) -> int:
    return len(text.partition(".")[2])


def ungrounded_numbers(text: str, payload: dict[str, Any]) -> set[str]:
    """Numbers in `text` that match nothing in the payload, allowing rounding and ratio-to-percent."""
    source = json.dumps(payload, default=str)
    # A looser pattern on the source side: any digits it contains are legitimate to repeat.
    known = [float(m) for m in re.findall(r"\d+(?:\.\d+)?", source.replace(",", " "))]
    known += [float(m.replace(",", "")) for m in re.findall(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?", source)]
    bad = set()
    for token in _numbers(text):
        value, places = float(token), _decimals(token)
        tolerance = 0.5 * 10**-places + 1e-9
        if not any(abs(k - value) <= tolerance or abs(k * 100 - value) <= tolerance for k in known):
            bad.add(token)
    return bad


def unknown_refs(refs: list[str], text: str, valid: set[str]) -> set[str]:
    return (set(refs) | set(_REF.findall(text))) - valid
