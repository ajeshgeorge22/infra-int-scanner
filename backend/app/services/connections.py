from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.connectors.base import ConnectionSpec, ConnectorError
from app.connectors.registry import CONNECTORS, build_connector
from app.database.tables import Connection, Environment, utcnow
from app.errors import ConflictError, NotFoundError, ValidationFailedError
from app.models.api import ConnectionIn, ConnectionOut, ConnectionPatch, EnvironmentIn, EnvironmentOut
from app.models.domain import ConnectionKind, ConnectionTest
from app.security import MASK, SecretBox


def get_environment(session: Session, environment_id: str) -> Environment:
    row = session.get(Environment, environment_id)
    if row is None:
        raise NotFoundError("That environment does not exist.")
    return row


def environment_out(session: Session, row: Environment) -> EnvironmentOut:
    count = session.scalar(
        select(func.count()).select_from(Connection).where(Connection.environment_id == row.id)
    )
    return EnvironmentOut.model_validate(row).model_copy(update={"connection_count": count or 0})


def save_environment(session: Session, data: EnvironmentIn, row: Environment | None = None) -> EnvironmentOut:
    row = row or Environment()
    row.name, row.description, row.policy_overrides = data.name, data.description, data.policy_overrides
    session.add(row)
    try:
        session.flush()
    except IntegrityError as exc:
        raise ConflictError(f"An environment named {data.name!r} already exists.") from exc
    return environment_out(session, row)


def get_connection(session: Session, connection_id: str) -> Connection:
    row = session.get(Connection, connection_id)
    if row is None:
        raise NotFoundError("That connection does not exist.")
    return row


def connection_out(row: Connection) -> ConnectionOut:
    data = {c: getattr(row, c) for c in ConnectionOut.model_fields if c != "secrets"}
    return ConnectionOut(**data, secrets={name: MASK for name in row.secret_fields})


def _validate(kind: ConnectionKind, config: dict[str, Any], secrets: dict[str, str]) -> dict[str, Any]:
    try:
        return CONNECTORS[kind].validate_config(config, secrets).model_dump(exclude_none=True)
    except ConnectorError as exc:
        raise ValidationFailedError(exc.message, code="invalid_connection") from exc


def _flush(session: Session, name: str) -> None:
    try:
        session.flush()
    except IntegrityError as exc:
        raise ConflictError(f"This environment already has a connection named {name!r}.") from exc


def create_connection(session: Session, box: SecretBox, data: ConnectionIn) -> ConnectionOut:
    get_environment(session, data.environment_id)
    secrets = {k: v for k, v in data.secrets.items() if v}
    row = Connection(
        environment_id=data.environment_id,
        name=data.name,
        kind=data.kind.value,
        config=_validate(data.kind, data.config, secrets),
        secrets_encrypted=box.encrypt(secrets),
        secret_fields=sorted(secrets),
        enabled=data.enabled,
    )
    session.add(row)
    _flush(session, data.name)
    return connection_out(row)


def _origin(config: dict[str, Any]) -> tuple[str, str | None, int | None]:
    parts = urlsplit(str(config.get("url") or config.get("api_server") or ""))
    return parts.scheme, parts.hostname, parts.port


def update_connection(
    session: Session, box: SecretBox, row: Connection, patch: ConnectionPatch
) -> ConnectionOut:
    given = {k: v for k, v in (patch.secrets or {}).items() if v != MASK}
    # Stored secrets are only decrypted when the change needs them.
    if patch.config is not None or given:
        config = patch.config if patch.config is not None else row.config
        kept = {name for name in row.secret_fields if name not in given}
        if kept and _origin(config) != _origin(row.config):
            raise ValidationFailedError(
                "The address changed, so enter the credentials again. This prevents a stored credential from being "
                "sent to a different server.",
                code="credentials_required",
                details={"fields": sorted(kept)},
            )
        if given:
            secrets = {k: v for k, v in {**box.decrypt(row.secrets_encrypted), **given}.items() if v}
            row.config = _validate(ConnectionKind(row.kind), config, secrets)
            row.secrets_encrypted, row.secret_fields = box.encrypt(secrets), sorted(secrets)
        else:
            row.config = _validate(ConnectionKind(row.kind), config, {})
        row.last_test_ok = row.last_test_message = row.last_test_at = None
    if patch.name is not None:
        row.name = patch.name
    if patch.enabled is not None:
        row.enabled = patch.enabled
    _flush(session, row.name)
    return connection_out(row)


def to_spec(row: Connection, box: SecretBox) -> ConnectionSpec:
    return ConnectionSpec(
        id=row.id,
        name=row.name,
        kind=ConnectionKind(row.kind),
        config=row.config,
        secrets=box.decrypt(row.secrets_encrypted),
    )


async def run_test(spec: ConnectionSpec) -> ConnectionTest:
    started = time.perf_counter()
    connector = None
    try:
        connector = build_connector(spec)
        return await connector.test_connection()
    except ConnectorError as exc:
        return ConnectionTest(
            ok=False,
            message=exc.message,
            latency_ms=round((time.perf_counter() - started) * 1000, 1),
            details={"code": exc.code},
        )
    except (KeyError, TypeError, AttributeError, ValueError, IndexError):
        return ConnectionTest(
            ok=False,
            message="The server replied in an unexpected format. Check the URL and type.",
            details={"code": "invalid_response"},
        )
    finally:
        if connector is not None:
            await connector.aclose()


def record_test(session: Session, connection_id: str, result: ConnectionTest) -> None:
    row = session.get(Connection, connection_id)
    if row is not None:
        row.last_test_ok, row.last_test_message, row.last_test_at = result.ok, result.message, utcnow()
