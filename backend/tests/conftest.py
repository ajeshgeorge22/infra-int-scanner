from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "demo" / "fixtures"))

# Tests must never pick up a developer's keys or .env file.
for name in (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENAI_BASE_URL",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_AUTH_TOKEN",
):
    os.environ.pop(name, None)
os.environ["LANGSMITH_TRACING"] = "false"

from server import FixtureServer

from app.config import Settings
from app.connectors.base import ConnectionSpec
from app.database.session import Database
from app.database.tables import Base
from app.main import create_app
from app.models.domain import CollectionScope, ConnectionKind

BLUEPRINTS = ROOT / "demo" / "blueprints"


@pytest.fixture
def fixture_server() -> Iterator[FixtureServer]:
    server = FixtureServer()
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def scope() -> CollectionScope:
    end = datetime.now(UTC)
    return CollectionScope(start=end - timedelta(minutes=15), end=end)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    url = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'test.db'}"
    return Settings(
        _env_file=None,
        app_env="test",
        database_url=url,
        app_secret_key=Fernet.generate_key().decode(),
        worker_poll_seconds=0.02,
        log_level="CRITICAL",
    )


@pytest.fixture(scope="session")
def _migrated_postgres() -> None:
    if url := os.environ.get("TEST_DATABASE_URL"):
        db = Database(url)
        Base.metadata.drop_all(db.engine)
        with db.engine.begin() as connection:
            connection.exec_driver_sql("DROP TABLE IF EXISTS alembic_version")
        command.upgrade(db.alembic_config(), "head")
        db.dispose()


@pytest.fixture
def db(settings: Settings, _migrated_postgres: None) -> Iterator[Database]:
    database = Database(settings.database_url)
    if settings.database_url.startswith("sqlite"):
        command.upgrade(database.alembic_config(), "head")
    else:
        with database.engine.begin() as connection:
            for table in reversed(Base.metadata.sorted_tables):
                connection.execute(table.delete())
    yield database
    database.dispose()


@pytest.fixture
def client(settings: Settings, db: Database) -> Iterator[TestClient]:
    with TestClient(create_app(settings, db), raise_server_exceptions=False) as test_client:
        yield test_client


def make_spec(
    kind: ConnectionKind, server: FixtureServer, secrets: dict | None = None, **config: object
) -> ConnectionSpec:
    base: dict = {
        ConnectionKind.KUBERNETES: {"api_server": server.url, "namespaces": ["demo"]},
        ConnectionKind.PROMETHEUS: {"url": server.url},
        ConnectionKind.GRAFANA: {"url": server.url, "public_url": "http://localhost:3180"},
        ConnectionKind.ELASTICSEARCH: {"url": server.url, "index": "app-logs-*"},
        ConnectionKind.SPLUNK: {"url": server.url, "index": "app_logs"},
    }[kind]
    return ConnectionSpec(
        id=f"c-{kind.value}", name=kind.value, kind=kind, config={**base, **config}, secrets=secrets or {}
    )


def wait_until(check: object, timeout: float = 10) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():  # type: ignore[operator]
            return
        time.sleep(0.02)
    raise AssertionError("condition was not met in time")
