from __future__ import annotations

import re
from typing import Any

from pydantic import Field, field_validator

from app.connectors.base import ConnectorError, HttpConnector, HttpConnectorConfig
from app.connectors.logs import LogRecord, normalize_level, parse_timestamp, summarize_logs
from app.models.domain import CollectionResult, CollectionScope, ConnectionKind, ConnectionTest
from app.models.quantity import plural


class ElasticsearchConfig(HttpConnectorConfig):
    index: str = Field(description="Index or pattern to read, such as app-logs-*")
    kibana_url: str | None = Field(None, pattern=r"^https?://")
    timestamp_field: str = "@timestamp"
    service_field: str = "service.name"
    level_field: str = "log.level"
    message_field: str = "message"

    @field_validator("index")
    @classmethod
    def _bounded_index(cls, value: str) -> str:
        parts = [p.strip() for p in value.split(",")]
        for part in parts:
            if not re.fullmatch(r"[a-z0-9][a-z0-9._*-]*", part) or part == "_all":
                raise ValueError("must name specific lowercase indices, such as app-logs-*")
        return ",".join(parts)


def dig(source: dict[str, Any], path: str) -> Any:
    """Read a field stored either dotted ("log.level") or nested ({"log": {"level": ...}})."""
    if path in source:
        return source[path]
    current: Any = source
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


class ElasticsearchConnector(HttpConnector):
    kind = ConnectionKind.ELASTICSEARCH
    config_model = ElasticsearchConfig
    secret_fields = ("api_key", "username", "password")
    config: ElasticsearchConfig

    def auth_headers(self) -> dict[str, str]:
        key = self.spec.secrets.get("api_key")
        return {"Authorization": f"ApiKey {key}"} if key else {}

    def _auth(self) -> dict[str, Any]:
        user = self.spec.secrets.get("username")
        if user and not self.spec.secrets.get("api_key"):
            return {"auth": (user, self.spec.secrets.get("password", ""))}
        return {}

    async def test_connection(self) -> ConnectionTest:
        body, latency = await self.timed_test(f"/{self.config.index}/_count", **self._auth())
        payload = self.parse_json(body)
        if "count" not in payload:
            raise ConnectorError("invalid_response", "The endpoint is not an Elasticsearch search API.")
        return ConnectionTest(
            ok=True,
            message=f"Connected. {plural(payload['count'], 'document')} in {self.config.index}.",
            latency_ms=latency,
            details={"documents": payload["count"], "fixture": self.fixture},
        )

    async def collect(self, scope: CollectionScope) -> CollectionResult:
        cfg = self.config
        body = {
            "size": min(scope.max_log_records, 5000),
            "track_total_hits": True,
            "timeout": f"{max(1, int(cfg.timeout_seconds))}s",
            "sort": [{cfg.timestamp_field: "desc"}],
            "_source": [cfg.timestamp_field, cfg.service_field, cfg.level_field, cfg.message_field],
            "query": {
                "bool": {
                    "filter": [
                        {
                            "range": {
                                cfg.timestamp_field: {
                                    "gte": scope.start.isoformat(),
                                    "lte": scope.end.isoformat(),
                                }
                            }
                        }
                    ],
                    # Problems only; routine lines would use up the result limit.
                    "must_not": [
                        {"terms": {cfg.level_field: ["info", "INFO", "debug", "DEBUG", "trace", "TRACE"]}}
                    ],
                }
            },
        }
        payload = self.parse_json(
            await self.request("POST", f"/{cfg.index}/_search", json=body, **self._auth())
        )
        hits = payload.get("hits", {})
        records = []
        for hit in hits.get("hits", []):
            source = hit.get("_source", {})
            message = str(dig(source, cfg.message_field) or "")
            records.append(
                LogRecord(
                    timestamp=parse_timestamp(dig(source, cfg.timestamp_field), scope.end),
                    service=str(dig(source, cfg.service_field) or "unknown"),
                    level=normalize_level(dig(source, cfg.level_field), message),
                    message=message,
                )
            )
        total = hits.get("total", {}).get("value", len(records))
        return CollectionResult(
            evidence=summarize_logs(
                records,
                start=scope.start,
                end=scope.end,
                truncated=total > len(records),
                provenance=self.provenance(
                    query=f"{cfg.index}/_search: {cfg.timestamp_field} in window, excluding info, debug and trace",
                    location=cfg.kibana_url,
                ),
            )
        )
