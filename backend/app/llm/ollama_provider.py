from __future__ import annotations

from typing import Any

import httpx
from pydantic import ValidationError

from app.connectors.base import tls_context
from app.llm.base import SYSTEM_PROMPT, LLMError, LLMOptions, LLMTask, T
from app.models.domain import LLMUsage


class OllamaProvider:
    name = "ollama"

    def __init__(self, base_url: str, model: str, options: LLMOptions) -> None:
        self.model = model
        self._options = options
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=options.timeout_seconds,
            trust_env=False,
            verify=tls_context(),
        )

    async def generate(self, task: LLMTask, schema: type[T]) -> tuple[T, LLMUsage]:
        settings: dict[str, Any] = {"num_predict": self._options.max_output_tokens}
        if self._options.temperature is not None:
            settings["temperature"] = self._options.temperature
        try:
            response = await self._client.post(
                "/api/chat",
                json={
                    "model": self.model,
                    "stream": False,
                    "format": schema.model_json_schema(),
                    "options": settings,
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": task.user_prompt()},
                    ],
                },
            )
        except httpx.TimeoutException as exc:
            raise LLMError("timeout", "Ollama did not respond in time.", retryable=True) from exc
        except httpx.HTTPError as exc:
            raise LLMError(
                "unreachable", "Could not reach Ollama. Check that it is running.", retryable=True
            ) from exc
        if response.status_code == 404:
            raise LLMError(
                "model_not_found", f"Ollama has no model {self.model}. Run: ollama pull {self.model}"
            )
        if response.status_code >= 400:
            raise LLMError(
                "provider_error",
                f"Ollama returned HTTP {response.status_code}.",
                retryable=response.status_code >= 500,
            )
        try:
            body = response.json()
            if body.get("done_reason") == "length":
                raise LLMError("truncated", "The Ollama reply hit the output token limit.")
            parsed = schema.model_validate_json(body["message"]["content"])
        except (ValidationError, ValueError, KeyError, TypeError) as exc:
            raise LLMError(
                "invalid_output", "The local model did not return the expected structure."
            ) from exc
        return parsed, LLMUsage(
            provider=self.name,
            model=self.model,
            calls=1,
            input_tokens=body.get("prompt_eval_count", 0),
            output_tokens=body.get("eval_count", 0),
            cost_usd=0.0,
        )

    async def aclose(self) -> None:
        await self._client.aclose()
