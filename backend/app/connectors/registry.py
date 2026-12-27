from __future__ import annotations

from app.connectors.base import ConnectionSpec, Connector
from app.connectors.elasticsearch import ElasticsearchConnector
from app.connectors.grafana import GrafanaConnector
from app.connectors.kubernetes import KubernetesConnector
from app.connectors.prometheus import PrometheusConnector
from app.connectors.splunk import SplunkConnector
from app.models.domain import ConnectionKind

CONNECTORS: dict[ConnectionKind, type[Connector]] = {
    c.kind: c
    for c in (
        KubernetesConnector,
        PrometheusConnector,
        GrafanaConnector,
        ElasticsearchConnector,
        SplunkConnector,
    )
}


def build_connector(spec: ConnectionSpec) -> Connector:
    return CONNECTORS[spec.kind](spec)
