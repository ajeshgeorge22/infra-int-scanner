from __future__ import annotations

import openai
from pydantic import ValidationError

from app.llm.base import SYSTEM_PROMPT, LLMError, LLMOptions, LLMTask, T
from app.models.domain import LLMUsage


class OpenAIProvider:
    name = "openai"

    def __init__(self, api_key: str, model: str, options: LLMOptions, base_url: str | None = None) -> None:
        self.model = model
        self._options = options
        self._client = openai.AsyncOpenAI(
            api_key=api_key, base_url=base_url, timeout=options.timeout_seconds, max_retries=1
        )

    async def generate(self, task: LLMTask, schema: type[T]) -> tuple[T, LLMUsage]:
        extra = {} if self._options.temperature is None else {"temperature": self._options.temperature}
        try:
            completion = await self._client.chat.completions.parse(
                model=self.model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": task.user_prompt()},
                ],
                response_format=schema,
                max_completion_tokens=self._options.max_output_tokens,
                store=False,
                **extra,  # type: ignore[arg-type]
            )
        except openai.APITimeoutError as exc:
            raise LLMError("timeout", "OpenAI did not respond in time.", retryable=True) from exc
        except openai.AuthenticationError as exc:
            raise LLMError("invalid_credentials", "OpenAI rejected the API key.") from exc
        except openai.PermissionDeniedError as exc:
            raise LLMError("permission_denied", "The OpenAI key may not use this model.") from exc
        except openai.NotFoundError as exc:
            raise LLMError("model_not_found", f"OpenAI has no model named {self.model}.") from exc
        except openai.RateLimitError as exc:
            raise LLMError("rate_limited", "OpenAI rate limit or quota reached.", retryable=True) from exc
        except openai.APIStatusError as exc:
            raise LLMError(
                "provider_error", f"OpenAI returned HTTP {exc.status_code}.", retryable=exc.status_code >= 500
            ) from exc
        except openai.APIConnectionError as exc:
            raise LLMError("unreachable", "Could not reach OpenAI.", retryable=True) from exc
        except openai.LengthFinishReasonError as exc:
            raise LLMError("truncated", "The OpenAI reply hit the output token limit.") from exc
        except (ValidationError, openai.OpenAIError) as exc:
            raise LLMError(
                "invalid_output", "The OpenAI reply did not match the expected structure."
            ) from exc
        message = completion.choices[0].message
        if message.refusal or message.parsed is None:
            raise LLMError("refused", "The OpenAI model declined to answer.")
        usage = completion.usage
        return message.parsed, LLMUsage(
            provider=self.name,
            model=self.model,
            calls=1,
            input_tokens=usage.prompt_tokens if usage else 0,
            output_tokens=usage.completion_tokens if usage else 0,
        )

    async def aclose(self) -> None:
        await self._client.close()
