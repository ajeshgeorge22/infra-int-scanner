from __future__ import annotations

import json
import re

from pydantic import Field, field_validator

from app.connectors.base import ConnectorError, HttpConnector, HttpConnectorConfig
from app.connectors.logs import LogRecord, normalize_level, parse_timestamp, summarize_logs
from app.models.domain import CollectionResult, CollectionScope, ConnectionKind, ConnectionTest


class SplunkConfig(HttpConnectorConfig):
    index: str
    service_field: str = Field("service", pattern=r"^[A-Za-z_][\w.]*$")
    level_field: str = Field("level", pattern=r"^[A-Za-z_][\w.]*$")

    @field_validator("index")
    @classmethod
    def _plain_index(cls, value: str) -> str:
        # Restricting the name also prevents SPL from being injected through it.
        if not re.fullmatch(r"[a-z0-9_][a-z0-9_-]*", value):
            raise ValueError("must be a single index name without wildcards")
        return value


class SplunkConnector(HttpConnector):
    """Uses the search export endpoint, which streams one JSON object per line."""

    kind = ConnectionKind.SPLUNK
    config_model = SplunkConfig
    secret_fields = ("token",)
    config: SplunkConfig

    def auth_headers(self) -> dict[str, str]:
        token = self.spec.secrets.get("token")
        return {"Authorization": f"Bearer {token}"} if token else {}

    async def test_connection(self) -> ConnectionTest:
        body, latency = await self.timed_test("/services/server/info", params={"output_mode": "json"})
        entries = self.parse_json(body).get("entry", [])
        if not entries:
            raise ConnectorError("invalid_response", "The endpoint is not a Splunk management API.")
        return ConnectionTest(
            ok=True,
            message=f"Connected to Splunk {entries[0].get('content', {}).get('version', '')}.".replace(
                " .", "."
            ),
            latency_ms=latency,
            details={"fixture": self.fixture},
        )

    async def collect(self, scope: CollectionScope) -> CollectionResult:
        cfg = self.config
        limit = min(scope.max_log_records, 5000)
        search = (
            f'search index="{cfg.index}" NOT {cfg.level_field} IN ("info", "debug", "trace") '
            f"| head {limit} | fields _time, _raw, {cfg.service_field}, {cfg.level_field}"
        )
        body = await self.request(
            "POST",
            "/services/search/v2/jobs/export",
            data={
                "search": search,
                "output_mode": "json",
                "earliest_time": f"{scope.start.timestamp():.0f}",
                "latest_time": f"{scope.end.timestamp():.0f}",
                "max_time": str(max(1, int(cfg.timeout_seconds))),
            },
        )
        records: list[LogRecord] = []
        for line in body.splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError as exc:
                raise ConnectorError(
                    "invalid_response", "Splunk returned a malformed export stream."
                ) from exc
            for message in row.get("messages", []):
                if message.get("type") in ("ERROR", "FATAL"):
                    raise ConnectorError(
                        "query_failed", f"Splunk rejected the search: {message.get('text', '')}"
                    )
            result = row.get("result")
            if not result or row.get("preview"):
                continue
            raw = str(result.get("_raw", ""))
            records.append(
                LogRecord(
                    timestamp=parse_timestamp(result.get("_time"), scope.end),
                    service=str(result.get(cfg.service_field) or "unknown"),
                    level=normalize_level(result.get(cfg.level_field), raw),
                    message=raw,
                )
            )
        return CollectionResult(
            evidence=summarize_logs(
                records,
                start=scope.start,
                end=scope.end,
                truncated=len(records) >= limit,
                provenance=self.provenance(query=search),
            )
        )
