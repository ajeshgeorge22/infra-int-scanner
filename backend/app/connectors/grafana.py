from __future__ import annotations

from datetime import UTC, datetime

from pydantic import Field

from app.connectors.base import ConnectorError, HttpConnector, HttpConnectorConfig
from app.models.domain import CollectionResult, CollectionScope, ConnectionKind, ConnectionTest, EvidenceItem


class GrafanaConfig(HttpConnectorConfig):
    public_url: str | None = Field(
        None, pattern=r"^https?://", description="Browser-facing URL used for links"
    )
    dashboard_tag: str = Field("", max_length=100)
    max_dashboards: int = Field(20, ge=1, le=100)


class GrafanaConnector(HttpConnector):
    """Reads dashboard metadata only. Numbers come from the metrics source behind Grafana."""

    kind = ConnectionKind.GRAFANA
    config_model = GrafanaConfig
    secret_fields = ("api_token",)
    config: GrafanaConfig

    def auth_headers(self) -> dict[str, str]:
        token = self.spec.secrets.get("api_token")
        return {"Authorization": f"Bearer {token}"} if token else {}

    async def test_connection(self) -> ConnectionTest:
        body, latency = await self.timed_test("/api/health")
        health = self.parse_json(body)
        if "database" not in health:
            raise ConnectorError("invalid_response", "The endpoint is not a Grafana server.")
        found = await self.get_json("/api/search", params={"type": "dash-db", "limit": 1})
        return ConnectionTest(
            ok=True,
            message=f"Connected to Grafana {health.get('version', '(version hidden)')}. "
            + ("Dashboards are readable." if found else "No dashboards are visible to this account."),
            latency_ms=latency,
            details={"fixture": self.fixture},
        )

    async def collect(self, scope: CollectionScope) -> CollectionResult:
        params: dict[str, str | int] = {"type": "dash-db", "limit": self.config.max_dashboards}
        if self.config.dashboard_tag:
            params["tag"] = self.config.dashboard_tag
        dashboards = await self.get_json("/api/search", params=params)
        base = (self.config.public_url or self.config.url).rstrip("/")
        now = datetime.now(UTC)
        return CollectionResult(
            evidence=[
                EvidenceItem(
                    kind="dashboard",
                    resource=f"dashboard/{d.get('uid', '')}",
                    title=f"Grafana dashboard: {d.get('title', 'Untitled')}",
                    data={
                        "title": d.get("title"),
                        "folder": d.get("folderTitle"),
                        "tags": d.get("tags", []),
                        "url": base + str(d.get("url", "")),
                    },
                    observed_at=now,
                    provenance=self.provenance(query="/api/search", location=str(d.get("url", ""))),
                )
                for d in dashboards[: self.config.max_dashboards]
            ]
        )
