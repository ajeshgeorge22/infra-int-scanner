from __future__ import annotations

from typing import Any

from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import Settings
from app.database.tables import ProviderSettingsRow
from app.llm.base import LLMError, LLMTask
from app.llm.factory import ProviderSettings, build_provider, provider_catalog, resolve_model
from app.llm.pricing import estimate_cost, load_prices
from app.models.domain import LLMUsage


class ConnectivityCheck(BaseModel):
    ok: bool


def current_settings(session: Session, settings: Settings) -> ProviderSettings:
    row = session.get(ProviderSettingsRow, 1)
    return ProviderSettings.model_validate(row.settings) if row else ProviderSettings.from_env(settings)


def save_settings(session: Session, choice: ProviderSettings, settings: Settings) -> None:
    build_provider(choice, settings)  # Rejects a provider that has no key or model.
    row = session.get(ProviderSettingsRow, 1) or ProviderSettingsRow(id=1)
    row.settings = choice.model_dump()
    session.add(row)


def provider_status(session: Session, settings: Settings) -> dict[str, Any]:
    choice = current_settings(session, settings)
    return {
        "active": {**choice.model_dump(), "resolved_model": resolve_model(choice, settings)},
        "providers": provider_catalog(settings),
    }


async def check_provider(choice: ProviderSettings, settings: Settings) -> dict[str, Any]:
    """Send a request that contains no scan data."""
    provider = build_provider(choice, settings)
    try:
        _, usage = await provider.generate(
            LLMTask("connectivity_check", "Reply with ok set to true.", {}), ConnectivityCheck
        )
        return {"ok": True, "message": f"The test succeeded with model {usage.model}."}
    except LLMError as exc:
        return {"ok": False, "message": exc.message, "code": exc.code}
    finally:
        await provider.aclose()


def with_cost(usage: LLMUsage, settings: Settings) -> LLMUsage:
    if usage.cost_usd is not None or usage.calls == 0:
        return usage
    cost = estimate_cost(
        load_prices(settings.llm_prices_file), usage.model, usage.input_tokens, usage.output_tokens
    )
    return usage.model_copy(update={"cost_usd": cost})
