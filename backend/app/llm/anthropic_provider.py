from __future__ import annotations

import anthropic
from pydantic import ValidationError

from app.llm.base import SYSTEM_PROMPT, LLMError, LLMOptions, LLMTask, T
from app.models.domain import LLMUsage

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class AnthropicProvider:
    """Claude through the official SDK. Current models reject sampling settings, so temperature is not sent."""

    name = "anthropic"

    def __init__(self, api_key: str, model: str, options: LLMOptions, base_url: str | None = None) -> None:
        self.model = model
        self._options = options
        self._client = anthropic.AsyncAnthropic(
            api_key=api_key, base_url=base_url, timeout=options.timeout_seconds, max_retries=1
        )

    async def generate(self, task: LLMTask, schema: type[T]) -> tuple[T, LLMUsage]:
        try:
            # If a safety classifier declines the request, the API retries it on a fallback model.
            response = await self._client.beta.messages.parse(
                model=self.model,
                max_tokens=self._options.max_output_tokens,
                system=SYSTEM_PROMPT,
                messages=[{"role": "user", "content": task.user_prompt()}],
                output_format=schema,
                output_config={"effort": "low"},  # Short summaries over data that is already analyzed.
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.APITimeoutError as exc:
            raise LLMError("timeout", "Anthropic did not respond in time.", retryable=True) from exc
        except anthropic.AuthenticationError as exc:
            raise LLMError("invalid_credentials", "Anthropic rejected the API key.") from exc
        except anthropic.PermissionDeniedError as exc:
            raise LLMError("permission_denied", "The Anthropic key may not use this model.") from exc
        except anthropic.NotFoundError as exc:
            raise LLMError("model_not_found", f"Anthropic has no model named {self.model}.") from exc
        except anthropic.RateLimitError as exc:
            raise LLMError("rate_limited", "Anthropic rate limit reached.", retryable=True) from exc
        except anthropic.APIStatusError as exc:
            raise LLMError(
                "provider_error",
                f"Anthropic returned HTTP {exc.status_code}.",
                retryable=exc.status_code >= 500,
            ) from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError("unreachable", "Could not reach Anthropic.", retryable=True) from exc
        except (ValidationError, ValueError) as exc:
            raise LLMError(
                "invalid_output", "The Claude reply did not match the expected structure."
            ) from exc
        if response.stop_reason == "refusal":
            raise LLMError("refused", "Claude declined to answer.")
        if response.stop_reason == "max_tokens":
            raise LLMError("truncated", "The Claude reply hit the output token limit.")
        if response.stop_reason == "schema_enforcement_failed":
            raise LLMError(
                "invalid_output", "Claude could not produce the expected structure.", retryable=True
            )
        if response.parsed_output is None:
            raise LLMError("invalid_output", "Claude returned no structured output.")
        return response.parsed_output, LLMUsage(
            provider=self.name,
            model=response.model,
            calls=1,
            input_tokens=response.usage.input_tokens,
            output_tokens=response.usage.output_tokens,
        )

    async def aclose(self) -> None:
        await self._client.close()
