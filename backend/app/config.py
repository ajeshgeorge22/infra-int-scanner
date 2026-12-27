from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.models.policy import AnalysisPolicy


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    app_env: Literal["development", "production", "test"] = "development"
    database_url: str = "postgresql+psycopg://infra:infra@localhost:5480/infra"
    app_secret_key: SecretStr | None = None  # Fernet key that encrypts stored connection credentials.
    log_level: str = "INFO"
    log_json: bool = True

    allowed_hosts: Annotated[list[str], NoDecode] = ["localhost", "127.0.0.1", "backend", "testserver"]
    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173", "http://localhost:3080"]

    # Limits
    max_request_bytes: int = 5_000_000
    max_blueprint_bytes: int = 1_000_000
    max_blueprints_per_scan: int = 20
    max_time_range_minutes: int = 24 * 60
    max_series_per_query: int = 100
    max_evidence_per_scan: int = 2000

    # Worker
    worker_concurrency: int = Field(1, ge=1, le=8)
    worker_poll_seconds: float = 1.0
    worker_stale_seconds: int = 120
    shutdown_grace_seconds: float = 20
    scan_timeout_seconds: float = 300
    collect_timeout_seconds: float = 45
    agent_timeout_seconds: float = 60
    agent_concurrency: int = Field(4, ge=1, le=16)
    agent_max_attempts: int = Field(2, ge=1, le=5)

    # Retention. 0 keeps scans forever.
    scan_retention_days: int = Field(30, ge=0)

    # Kubernetes. Kubeconfig files may only be read from this directory.
    kubeconfig_dir: Path | None = None

    # LLM. Credentials and cloud endpoints come only from the environment.
    llm_provider: Literal["mock", "openai", "anthropic", "ollama"] = "mock"
    llm_share_level: Literal["none", "findings", "evidence"] = "findings"
    llm_timeout_seconds: float = 45
    llm_max_output_tokens: int = 8000
    llm_temperature: float | None = None
    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None
    openai_model: str | None = None
    anthropic_api_key: SecretStr | None = None
    anthropic_base_url: str | None = None
    anthropic_model: str = "claude-opus-5-6"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1:8b"
    llm_prices_file: Path | None = None

    analysis_policy_file: Path | None = None

    @field_validator("allowed_hosts", "cors_origins", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        return [v.strip() for v in value.split(",") if v.strip()] if isinstance(value, str) else value

    def load_policy(self) -> AnalysisPolicy:
        if self.analysis_policy_file is None:
            return AnalysisPolicy()
        raw = yaml.safe_load(self.analysis_policy_file.read_text(encoding="utf-8")) or {}
        return AnalysisPolicy().merged(raw)


@lru_cache
def get_settings() -> Settings:
    return Settings()
