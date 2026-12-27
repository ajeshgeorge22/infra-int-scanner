from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime
from typing import Any

from pydantic import Field, field_validator

from app.connectors.base import ConnectorError, HttpConnector, HttpConnectorConfig
from app.connectors.metric_catalog import BY_KEY, CATALOG, MetricDef
from app.connectors.series import clean, downsample, summarize
from app.models.domain import (
    CollectionResult,
    CollectionScope,
    ConnectionKind,
    ConnectionTest,
    EvidenceItem,
)

QUERY_CONCURRENCY = 6
MAX_SAMPLES_PER_SERIES = 720


class PrometheusConfig(HttpConnectorConfig):
    service_label: str = Field("service", pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")
    scope_selector: str = Field("", max_length=500, description='Label matchers such as namespace="shop"')
    metric_mappings: dict[str, str] = Field(default_factory=dict)
    max_series: int = Field(50, ge=1, le=100)

    @field_validator("scope_selector")
    @classmethod
    def _matchers_only(cls, value: str) -> str:
        value = value.strip().strip(",")
        matcher = r'[a-zA-Z_][a-zA-Z0-9_]*\s*(?:=~|!~|!=|=)\s*"(?:[^"\\]|\\.)*"'
        if value and not re.fullmatch(rf"{matcher}(?:\s*,\s*{matcher})*", value):
            raise ValueError('must be label matchers such as namespace="shop",env="prod"')
        return value

    @field_validator("metric_mappings")
    @classmethod
    def _known_keys(cls, value: dict[str, str]) -> dict[str, str]:
        unknown = sorted(set(value) - set(BY_KEY))
        if unknown:
            raise ValueError(f"unknown metric keys: {', '.join(unknown)}")
        if any(len(q) > 2000 for q in value.values()):
            raise ValueError("queries must be at most 2000 characters")
        return value


class PrometheusConnector(HttpConnector):
    kind = ConnectionKind.PROMETHEUS
    config_model = PrometheusConfig
    secret_fields = ("bearer_token",)
    config: PrometheusConfig

    def auth_headers(self) -> dict[str, str]:
        token = self.spec.secrets.get("bearer_token")
        return {"Authorization": f"Bearer {token}"} if token else {}

    async def _api(self, path: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        payload = await self.get_json(path, params={**params, "timeout": f"{self.config.timeout_seconds:g}s"})
        if not isinstance(payload, dict) or payload.get("status") != "success":
            message = (
                payload.get("error", "unexpected response")
                if isinstance(payload, dict)
                else "unexpected response"
            )
            raise ConnectorError("query_failed", f"Prometheus rejected a query: {message}")
        return payload.get("data", {}).get("result", [])

    async def instant_query(self, query: str, at: datetime | None = None) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"query": query}
        if at:
            params["time"] = at.timestamp()
        return await self._api("/api/v1/query", params)

    async def range_query(self, query: str, scope: CollectionScope, step: int) -> list[dict[str, Any]]:
        return await self._api(
            "/api/v1/query_range",
            {"query": query, "start": scope.start.timestamp(), "end": scope.end.timestamp(), "step": step},
        )

    async def test_connection(self) -> ConnectionTest:
        body, latency = await self.timed_test("/api/v1/query", params={"query": "count(up)"})
        payload = self.parse_json(body)
        if payload.get("status") != "success":
            raise ConnectorError("invalid_response", "The endpoint is not a Prometheus query API.")
        result = payload["data"]["result"]
        targets = int(float(result[0]["value"][1])) if result else 0
        return ConnectionTest(
            ok=True,
            message=f"Connected. {targets} scrape targets found.",
            latency_ms=latency,
            details={"scrape_targets": targets, "fixture": self.fixture},
        )

    def _queries(self, metric: MetricDef, rate: str) -> list[str]:
        templates = (
            [self.config.metric_mappings[metric.key]]
            if metric.key in self.config.metric_mappings
            else list(metric.queries)
        )
        return [
            # An empty scope can leave a dangling comma before the closing brace.
            re.sub(
                r",\s*}", "}", metric.render(self.config.service_label, self.config.scope_selector, rate, t)
            )
            for t in templates
        ]

    async def _collect_metric(
        self, metric: MetricDef, scope: CollectionScope, step: int, rate: str
    ) -> list[EvidenceItem]:
        """The first expression with data wins for each component. Nodes take one expression for all of them."""
        found: list[EvidenceItem] = []
        done: set[str] = set()
        for query in self._queries(metric, rate):
            try:
                series = await self.range_query(query, scope, step)
            except ConnectorError:
                if found:  # What an earlier expression returned is still valid.
                    break
                raise
            items = self._normalize(metric, query, series, scope, step)
            found += [i for i in items if i.resource not in done]
            done |= {i.resource for i in items}
            if found and metric.entity == "node":
                break
        return found[: self.config.max_series]

    def _normalize(
        self, metric: MetricDef, query: str, series: list[dict[str, Any]], scope: CollectionScope, step: int
    ) -> list[EvidenceItem]:
        items: list[EvidenceItem] = []
        expected = scope.window_seconds // step + 1
        assumptions = list(metric.assumptions)
        if len(series) > self.config.max_series:
            assumptions.append(f"Only {self.config.max_series} of {len(series)} series were kept.")
        for entry in series[: self.config.max_series]:
            labels = entry.get("metric", {})
            points = clean(entry.get("values", []))
            if not points:
                continue
            if metric.entity == "node":
                name = labels.get("node") or labels.get("instance") or "unknown"
                resource = f"node/{name}"
            else:
                name = labels.get(self.config.service_label)
                if not name:  # Cannot be attributed to a component.
                    continue
                resource = name
            title = f"{metric.title} for {name}"
            if metric.extra_label and labels.get(metric.extra_label):
                title += f" {metric.extra_word} {labels[metric.extra_label]}"
            stats = summarize(points, expected)
            items.append(
                EvidenceItem(
                    kind="timeseries",
                    resource=resource,
                    title=title,
                    metric=metric.key,
                    unit=metric.unit,
                    value=stats["recent_avg"],
                    data={
                        "stats": stats,
                        "points": downsample(points),
                        "labels": labels,
                        "step_seconds": step,
                    },
                    observed_at=datetime.fromtimestamp(points[-1][0], UTC),
                    window_start=datetime.fromtimestamp(points[0][0], UTC),
                    window_end=datetime.fromtimestamp(points[-1][0], UTC),
                    provenance=self.provenance(query=query, assumptions=assumptions),
                )
            )
        return items

    async def collect(self, scope: CollectionScope) -> CollectionResult:
        step = max(scope.step_seconds, -(-scope.window_seconds // MAX_SAMPLES_PER_SERIES))
        rate = f"{max(60, 4 * step)}s"
        # One probe first: if the server is down, fail once instead of once per metric.
        await self.instant_query("vector(1)")
        semaphore = asyncio.Semaphore(QUERY_CONCURRENCY)
        wanted = [m for m in CATALOG if m.queries or m.key in self.config.metric_mappings]

        async def run(metric: MetricDef) -> list[EvidenceItem]:
            async with semaphore:
                return await self._collect_metric(metric, scope, step, rate)

        outcomes = await asyncio.gather(*(run(m) for m in wanted), return_exceptions=True)
        result = CollectionResult()
        for metric, outcome in zip(wanted, outcomes, strict=True):
            if isinstance(outcome, ConnectorError):
                issue = outcome.as_issue(self.spec.name)
                issue.message = f"{metric.title}: {issue.message}"
                result.issues.append(issue)
            elif isinstance(outcome, BaseException):
                raise outcome
            elif outcome:
                result.evidence.extend(outcome)
            else:
                result.missing_metrics.append(metric.key)
        return result
