import pytest

from app.agents.base import fmt
from app.connectors.series import clean, downsample, percentile, summarize
from app.llm.grounding import ungrounded_numbers, unknown_refs
from app.llm.pricing import PRICES, estimate_cost
from app.models.domain import LLMUsage, Priority
from app.models.policy import AnalysisPolicy, Band
from app.models.quantity import parse_bytes, parse_compose_bytes, parse_cpu


def test_quantities() -> None:
    assert parse_cpu("250m") == 0.25
    assert parse_cpu(2) == 2
    assert parse_cpu("1500000n") == pytest.approx(0.0015)
    assert parse_bytes("256Mi") == 268435456
    assert parse_bytes("1G") == 1e9
    assert parse_bytes("lots") is None
    assert parse_compose_bytes("512M") == 512 * 2**20


@pytest.mark.parametrize(
    ("value", "unit", "text"),
    [
        (1, "instances", "1 instance"),
        (2, "instances", "2 instances"),
        (1, "s", "1.00 s"),
        (1, "req/s", "1 req/s"),
    ],
)
def test_units_agree_with_the_number(value: float, unit: str, text: str) -> None:
    assert fmt(value, unit) == text


def test_series_statistics() -> None:
    points = clean([[0, "1"], [1, "NaN"], [2, "3"], [3, "+Inf"], [4, "5"]])
    assert points == [(0, 1), (2, 3), (4, 5)]
    stats = summarize(points, expected_samples=6)
    assert (stats["avg"], stats["max"], stats["coverage"]) == (3, 5, 0.5)
    assert (stats["early_avg"], stats["recent_avg"]) == (1, 5)
    assert percentile([1, 2, 3, 4], 0.5) == 2.5


def test_downsample_keeps_the_mean() -> None:
    points = [(float(i), float(i)) for i in range(1000)]
    reduced = downsample(points, 100)
    assert len(reduced) == 100
    assert sum(v for _, v in reduced) / 100 == pytest.approx(499.5)


def test_bands() -> None:
    band = Band(medium=1, high=2, critical=3)
    assert [band.classify(v) for v in (0.5, 1, 2, 3)] == [
        None,
        Priority.MEDIUM,
        Priority.HIGH,
        Priority.CRITICAL,
    ]
    with pytest.raises(ValueError, match="must increase"):
        Band(medium=2, high=1)


def test_policy_overrides_are_validated() -> None:
    policy = AnalysisPolicy().merged({"latency_p95_objective": 0.3})
    assert policy.latency_priority(0.4, policy.latency_p95_objective) == Priority.MEDIUM
    with pytest.raises(ValueError):
        AnalysisPolicy().merged({"no_such_setting": 1})


PAYLOAD = {"facts": ["Averaged 4.20 s against 1.00 s", "saturation 0.9312", "1,234 lines"], "refs": ["E-004"]}


@pytest.mark.parametrize(
    "text",
    [
        "It averaged 4.2 s (E-004).",
        "CPU was at 93%.",
        "CPU was at 93.1%.",
        "p95 on web-2 rose.",
        "1234 lines, or 1,234.",
    ],
)
def test_grounded_text_is_accepted(text: str) -> None:
    assert ungrounded_numbers(text, PAYLOAD) == set()


@pytest.mark.parametrize("text", ["It averaged 5.7 s.", "It tripled to 12.6 s.", "97% of requests failed."])
def test_invented_numbers_are_caught(text: str) -> None:
    assert ungrounded_numbers(text, PAYLOAD)


def test_unknown_refs() -> None:
    assert unknown_refs(["E-004"], "see E-099", {"E-004"}) == {"E-099"}


def test_costs() -> None:
    assert estimate_cost(PRICES, "claude-opus-5-6", 1_000_000, 100_000) == 6.0
    assert estimate_cost(PRICES, "some-other-model", 1, 1) is None
    known = LLMUsage(calls=1, cost_usd=1.0)
    assert known.merged(LLMUsage(calls=1, cost_usd=None)).cost_usd is None
    assert known.merged(LLMUsage(calls=1, cost_usd=0.5)).cost_usd == 1.5
