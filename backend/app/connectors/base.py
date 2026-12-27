"""Connector contract and the bounded HTTP client every HTTP connector uses."""

from __future__ import annotations

import json
import ssl
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from app.models.domain import (
    CollectionIssue,
    CollectionResult,
    CollectionScope,
    ConnectionKind,
    ConnectionTest,
    Provenance,
    SourceKind,
)
from app.security import redact, safe_url

MAX_RESPONSE_BYTES = 20_000_000
FIXTURE_HEADER = "x-telemetry-fixture"


@lru_cache
def tls_context() -> ssl.SSLContext:
    """Loading the trust store takes long enough to matter when every scan opens several clients."""
    return ssl.create_default_context()


class ConnectorError(Exception):
    def __init__(self, code: str, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable

    def as_issue(self, source: str) -> CollectionIssue:
        return CollectionIssue(source=source, code=self.code, message=self.message, retryable=self.retryable)


class ConnectorConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timeout_seconds: float = Field(10, gt=0, le=60)


class HttpConnectorConfig(ConnectorConfig):
    url: str
    verify_tls: bool = True

    @field_validator("url")
    @classmethod
    def _check_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("must be an http:// or https:// URL")
        if parts.username or parts.password:
            raise ValueError("must not contain credentials; use the credential fields instead")
        if parts.query or parts.fragment:
            raise ValueError("must not contain a query string or fragment")
        return value


@dataclass
class ConnectionSpec:
    """A stored connection with its credentials decrypted, held only in memory."""

    id: str
    name: str
    kind: ConnectionKind
    config: dict[str, Any] = field(default_factory=dict)
    secrets: dict[str, str] = field(default_factory=dict, repr=False)


class Connector(ABC):
    kind: ConnectionKind
    config_model: type[ConnectorConfig]
    secret_fields: tuple[str, ...] = ()

    def __init__(self, spec: ConnectionSpec) -> None:
        self.spec = spec
        self.config: Any = self.validate_config(spec.config, spec.secrets)
        self.fixture = False

    @classmethod
    def validate_config(cls, config: dict[str, Any], secrets: dict[str, str]) -> ConnectorConfig:
        unknown = set(secrets) - set(cls.secret_fields)
        if unknown:
            raise ConnectorError("invalid_config", f"Unknown credential fields: {', '.join(sorted(unknown))}")
        try:
            return cls.config_model.model_validate(config)
        except ValidationError as exc:
            problems = "; ".join(
                f"{'.'.join(str(p) for p in e['loc']) or 'config'}: {e['msg'].removeprefix('Value error, ')}"
                for e in exc.errors(include_input=False, include_url=False)
            )
            raise ConnectorError("invalid_config", problems) from None

    @abstractmethod
    async def test_connection(self) -> ConnectionTest: ...

    @abstractmethod
    async def collect(self, scope: CollectionScope) -> CollectionResult: ...

    async def aclose(self) -> None:  # noqa: B027 - optional hook
        """Release network resources."""

    def provenance(self, query: str | None = None, location: str | None = None, **extra: Any) -> Provenance:
        return Provenance(
            source=SourceKind(self.kind.value),
            connection_id=self.spec.id,
            connection_name=self.spec.name,
            query=query,
            location=location,
            fixture=self.fixture,
            **extra,
        )


class HttpConnector(Connector):
    def __init__(self, spec: ConnectionSpec) -> None:
        super().__init__(spec)
        self._client = httpx.AsyncClient(
            base_url=self.config.url,
            timeout=self.config.timeout_seconds,
            verify=tls_context() if self.config.verify_tls else False,
            follow_redirects=False,  # A redirect could forward credentials to another host.
            headers={"Accept": "application/json", **self.auth_headers()},
            trust_env=False,
        )

    def auth_headers(self) -> dict[str, str]:
        return {}

    async def aclose(self) -> None:
        await self._client.aclose()

    async def request(self, method: str, path: str, **kwargs: Any) -> bytes:
        label = self.kind.value.capitalize()
        try:
            async with self._client.stream(method, path, **kwargs) as response:
                self.fixture = self.fixture or FIXTURE_HEADER in response.headers
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise ConnectorError("response_too_large", f"{label} returned more than 20 MB.")
                status = response.status_code
        except httpx.TimeoutException as exc:
            raise ConnectorError(
                "timeout",
                f"{label} did not respond within {self.config.timeout_seconds:g} s.",
                retryable=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise ConnectorError(
                "unreachable",
                f"Could not reach {label} at {safe_url(self.config.url)} ({type(exc).__name__}).",
                retryable=True,
            ) from exc
        if status in (401, 403):
            raise ConnectorError("unauthorized", f"{label} rejected the credentials (HTTP {status}).")
        if status == 404:
            raise ConnectorError("not_found", f"{label} has no such endpoint or resource: {path}")
        if status == 429 or status >= 500:
            raise ConnectorError("server_error", f"{label} returned HTTP {status}.", retryable=True)
        if status >= 300:
            detail = redact(bytes(body[:300]).decode(errors="replace"))
            raise ConnectorError("request_rejected", f"{label} returned HTTP {status}: {detail}")
        return bytes(body)

    async def get_json(self, path: str, **kwargs: Any) -> Any:
        return self.parse_json(await self.request("GET", path, **kwargs))

    def parse_json(self, body: bytes) -> Any:
        try:
            return json.loads(body)
        except ValueError as exc:
            raise ConnectorError(
                "invalid_response",
                f"{self.kind.value.capitalize()} did not return valid JSON. Check the URL.",
            ) from exc

    async def timed_test(self, path: str, **kwargs: Any) -> tuple[Any, float]:
        started = time.perf_counter()
        body = await self.request("GET", path, **kwargs)
        return body, round((time.perf_counter() - started) * 1000, 1)
