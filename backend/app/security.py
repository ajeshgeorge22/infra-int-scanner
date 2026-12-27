"""Credential encryption, masking and redaction."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from cryptography.fernet import Fernet, InvalidToken

from app.config import Settings
from app.errors import ConfigurationError

MASK = "********"


class SecretBox:
    """Encrypts connection credentials at rest."""

    def __init__(self, key: str | None) -> None:
        self._fernet: Fernet | None = None
        if key:
            try:
                self._fernet = Fernet(key.encode())
            except ValueError as exc:
                raise ConfigurationError(
                    "APP_SECRET_KEY is not a valid Fernet key. Run the init command (scripts/platform) to generate one."
                ) from exc

    @classmethod
    def from_settings(cls, settings: Settings) -> SecretBox:
        return cls(settings.app_secret_key.get_secret_value() if settings.app_secret_key else None)

    def encrypt(self, values: dict[str, str]) -> str | None:
        if not values:
            return None
        if self._fernet is None:
            raise ConfigurationError(
                "APP_SECRET_KEY is not set, so credentials cannot be stored. Run the init command (scripts/platform) to create it."
            )
        return self._fernet.encrypt(json.dumps(values).encode()).decode()

    def decrypt(self, token: str | None) -> dict[str, str]:
        if not token:
            return {}
        if self._fernet is None:
            raise ConfigurationError("APP_SECRET_KEY is not set, so stored credentials cannot be read.")
        try:
            return json.loads(self._fernet.decrypt(token.encode()))
        except InvalidToken as exc:
            raise ConfigurationError(
                "Stored credentials cannot be decrypted with the current APP_SECRET_KEY. Enter them again."
            ) from exc


_SENSITIVE_KEY = r"[\w.-]*(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key|private[_-]?key|credential)[\w.-]*"

_REDACTIONS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.S),
        "[REDACTED:private-key]",
    ),
    (re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*"), "[REDACTED:jwt]"),
    (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{12,}"), "[REDACTED:api-key]"),
    (
        re.compile(r"\b(?:ghp|gho|ghs|ghu|github_pat|glpat|xox[abpr])[_-][A-Za-z0-9_-]{10,}"),
        "[REDACTED:token]",
    ),
    (re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), "[REDACTED:aws-key]"),
    (
        re.compile(r"(?i)\b(authorization\s*[:=]\s*)(?:(?:bearer|basic|splunk)\s+)?[^\s,;\"']+"),
        r"\1[REDACTED]",
    ),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 [REDACTED]"),
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@]*:[^/\s@]+@"), r"\1[REDACTED]@"),
    (
        re.compile(rf"(?i)([\"']?{_SENSITIVE_KEY}[\"']?\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&}}]+)"),
        r"\1[REDACTED]",
    ),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "[REDACTED:email]"),
    (re.compile(r"\b(?:\d[ -]?){13,16}\b"), "[REDACTED:number]"),
]


def redact(text: str) -> str:
    """Best-effort removal of secrets and personal identifiers from free text."""
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


def redact_data(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: redact_data(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [redact_data(v) for v in value]
    return value


def safe_url(url: str) -> str:
    """A URL without user info, query string or fragment."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path, "", ""))
