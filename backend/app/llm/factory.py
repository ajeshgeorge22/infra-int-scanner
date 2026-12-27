from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.config import Settings
from app.errors import ConfigurationError
from app.llm.anthropic_provider import AnthropicProvider
from app.llm.base import LLMOptions, LLMProvider
from app.llm.mock import MockProvider
from app.llm.ollama_provider import OllamaProvider
from app.llm.openai_provider import OpenAIProvider

ProviderName = Literal["mock", "openai", "anthropic", "ollama"]
ShareLevel = Literal["none", "findings", "evidence"]


class ProviderSettings(BaseModel):
    """What can be changed from the dashboard. Keys and cloud endpoints are environment-only: otherwise
    anyone who can reach the API could redirect a key to a server of their choice."""

    model_config = ConfigDict(extra="forbid")

    provider: ProviderName = "mock"
    model: str | None = Field(None, max_length=200)
    timeout_seconds: float = Field(45, ge=1, le=300)
    max_output_tokens: int = Field(8000, ge=256, le=32000)
    temperature: float | None = Field(None, ge=0, le=2)
    share_level: ShareLevel = "findings"

    @classmethod
    def from_env(cls, settings: Settings) -> ProviderSettings:
        return cls(
            provider=settings.llm_provider,
            timeout_seconds=settings.llm_timeout_seconds,
            max_output_tokens=settings.llm_max_output_tokens,
            temperature=settings.llm_temperature,
            share_level=settings.llm_share_level,
        )


def resolve_model(choice: ProviderSettings, settings: Settings) -> str | None:
    if choice.model and choice.provider != "mock":
        return choice.model
    return {
        "mock": MockProvider.model,
        "openai": settings.openai_model,
        "anthropic": settings.anthropic_model,
        "ollama": settings.ollama_model,
    }[choice.provider]


def provider_catalog(settings: Settings) -> list[dict[str, Any]]:
    """Which providers are usable. Reports whether a key exists, never any part of it."""
    return [
        {
            "provider": "mock",
            "label": "Mock (deterministic)",
            "configured": True,
            "external": False,
            "default_model": MockProvider.model,
            "endpoint": None,
            "requires": None,
            "supports_temperature": False,
        },
        {
            "provider": "ollama",
            "label": "Ollama (local)",
            "configured": True,
            "external": False,
            "default_model": settings.ollama_model,
            "endpoint": settings.ollama_base_url,
            "requires": None,
            "supports_temperature": True,
        },
        {
            "provider": "openai",
            "label": "OpenAI",
            "configured": settings.openai_api_key is not None,
            "external": True,
            "default_model": settings.openai_model,
            "endpoint": settings.openai_base_url or "https://api.openai.com/v1",
            "requires": "OPENAI_API_KEY",
            "supports_temperature": True,
        },
        {
            "provider": "anthropic",
            "label": "Anthropic",
            "configured": settings.anthropic_api_key is not None,
            "external": True,
            "default_model": settings.anthropic_model,
            "endpoint": settings.anthropic_base_url or "https://api.anthropic.com",
            "requires": "ANTHROPIC_API_KEY",
            "supports_temperature": False,
        },
    ]


def build_provider(choice: ProviderSettings, settings: Settings) -> LLMProvider:
    options = LLMOptions(choice.timeout_seconds, choice.max_output_tokens, choice.temperature)
    if choice.provider == "mock" or choice.share_level == "none":
        return MockProvider()
    model = resolve_model(choice, settings)
    if not model:
        raise ConfigurationError(f"Choose a model for {choice.provider}.")
    if choice.provider == "openai":
        if settings.openai_api_key is None:
            raise ConfigurationError("OPENAI_API_KEY is not set in the backend environment.")
        return OpenAIProvider(
            settings.openai_api_key.get_secret_value(), model, options, settings.openai_base_url
        )
    if choice.provider == "anthropic":
        if settings.anthropic_api_key is None:
            raise ConfigurationError("ANTHROPIC_API_KEY is not set in the backend environment.")
        return AnthropicProvider(
            settings.anthropic_api_key.get_secret_value(), model, options, settings.anthropic_base_url
        )
    return OllamaProvider(settings.ollama_base_url, model, options)
