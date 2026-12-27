"""Cost estimates. An unlisted model reports an unknown cost instead of a guess."""

from __future__ import annotations

from pathlib import Path

import yaml

# USD per million tokens (input, output), Anthropic list prices as of 2026-12.
PRICES: dict[str, tuple[float, float]] = {
    "claude-opus-5-6": (4.0, 20.0),
    "claude-opus-5-5": (4.0, 20.0),
    "claude-sonnet-5-6": (2.0, 10.0),
    "claude-sonnet-5-5": (2.0, 10.0),
}


def load_prices(path: Path | None) -> dict[str, tuple[float, float]]:
    """Extra prices come from a YAML file: {model: {input: 1.0, output: 2.0}}."""
    if path is None:
        return PRICES
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {**PRICES, **{m: (float(p["input"]), float(p["output"])) for m, p in raw.items()}}


def estimate_cost(
    prices: dict[str, tuple[float, float]], model: str, input_tokens: int, output_tokens: int
) -> float | None:
    if model not in prices:
        return None
    price_in, price_out = prices[model]
    return round((input_tokens * price_in + output_tokens * price_out) / 1_000_000, 6)
