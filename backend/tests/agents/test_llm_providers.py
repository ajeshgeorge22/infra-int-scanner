"""Provider behavior against a local HTTP stand-in. No paid API is called."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.config import Settings
from app.errors import ConfigurationError
from app.llm.base import LLMError, LLMTask
from app.llm.factory import ProviderSettings, build_provider, provider_catalog
from app.llm.mock import MockProvider
from app.models.domain import ReportNarrative

GOOD = json.dumps({"executive_summary": "All fine.", "key_risks": []})
TASK = LLMTask("report_narrative", "Summarize.", {"deterministic_summary": "All fine.", "findings": []})


class Stub(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), StubHandler)
        self.status, self.text, self.stop, self.delay = 200, GOOD, None, 0.0
        self.seen: list[tuple[str, dict, dict]] = []


class StubHandler(BaseHTTPRequestHandler):
    server: Stub

    def log_message(self, *_: object) -> None:
        return

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.seen.append((self.path, dict(self.headers), body))
        time.sleep(self.server.delay)
        text, stop = self.server.text, self.server.stop
        if self.server.status != 200:
            payload = {"error": {"type": "x", "message": "stub says no"}}
        elif "chat/completions" in self.path:
            payload = {
                "id": "1",
                "object": "chat.completion",
                "created": 1,
                "model": body["model"],
                "choices": [
                    {
                        "index": 0,
                        "finish_reason": stop or "stop",
                        "message": {"role": "assistant", "content": text},
                    }
                ],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
            }
        elif "/messages" in self.path:
            payload = {
                "id": "msg_1",
                "type": "message",
                "role": "assistant",
                "model": body["model"],
                "content": [{"type": "text", "text": text}],
                "stop_reason": stop or "end_turn",
                "stop_sequence": None,
                "usage": {"input_tokens": 11, "output_tokens": 7},
            }
        else:
            payload = {
                "message": {"content": text},
                "done_reason": stop or "stop",
                "prompt_eval_count": 11,
                "eval_count": 7,
            }
        raw = json.dumps(payload).encode()
        self.send_response(self.server.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        try:
            self.wfile.write(raw)
        except OSError:
            pass


@pytest.fixture
def stub():
    server = Stub()
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


def provider(name: str, stub: Stub, timeout: float = 5):
    url = f"http://127.0.0.1:{stub.server_address[1]}"
    settings = Settings(
        _env_file=None,
        openai_api_key="openai-test-key",
        openai_base_url=f"{url}/v1",
        openai_model="test-model",
        anthropic_api_key="anthropic-test-key",
        anthropic_base_url=url,
        ollama_base_url=url,
    )
    return build_provider(ProviderSettings(provider=name, timeout_seconds=timeout, temperature=0.1), settings)


CLOUD = ["openai", "anthropic", "ollama"]


@pytest.mark.parametrize("name", CLOUD)
async def test_structured_output_and_usage(name, stub) -> None:
    llm = provider(name, stub)
    result, usage = await llm.generate(TASK, ReportNarrative)
    await llm.aclose()
    assert result.executive_summary == "All fine."
    assert (usage.provider, usage.calls, usage.input_tokens, usage.output_tokens) == (name, 1, 11, 7)
    _, _, body = stub.seen[0]
    assert "key_risks" in json.dumps(body)  # The schema was sent, so the provider can enforce it.
    if name == "anthropic":
        assert "temperature" not in body


@pytest.mark.parametrize("name", CLOUD)
@pytest.mark.parametrize("text", ["not json", '{"executive_summary": "x"}'])
async def test_malformed_output(name, text, stub) -> None:
    stub.text = text
    llm = provider(name, stub)
    with pytest.raises(LLMError) as caught:
        await llm.generate(TASK, ReportNarrative)
    await llm.aclose()
    assert caught.value.code == "invalid_output"


@pytest.mark.parametrize("name", ["openai", "anthropic"])
async def test_invalid_credentials(name, stub) -> None:
    stub.status = 401
    llm = provider(name, stub)
    with pytest.raises(LLMError) as caught:
        await llm.generate(TASK, ReportNarrative)
    await llm.aclose()
    assert caught.value.code == "invalid_credentials" and not caught.value.retryable
    assert "test-key" not in caught.value.message


@pytest.mark.parametrize("name", CLOUD)
async def test_unknown_model(name, stub) -> None:
    stub.status = 404
    llm = provider(name, stub)
    with pytest.raises(LLMError) as caught:
        await llm.generate(TASK, ReportNarrative)
    await llm.aclose()
    assert caught.value.code == "model_not_found"


@pytest.mark.parametrize("name", CLOUD)
async def test_timeout(name, stub) -> None:
    stub.delay = 1
    llm = provider(name, stub, timeout=1)
    llm._client = llm._client.with_options(timeout=0.15, max_retries=0) if name != "ollama" else llm._client
    if name == "ollama":
        llm._client.timeout = 0.15
    with pytest.raises(LLMError) as caught:
        await llm.generate(TASK, ReportNarrative)
    await llm.aclose()
    assert caught.value.code == "timeout" and caught.value.retryable


@pytest.mark.parametrize(
    ("stop", "code"), [("refusal", "refused"), ("schema_enforcement_failed", "invalid_output")]
)
async def test_anthropic_stop_reasons(stop, code, stub) -> None:
    stub.stop = stop
    llm = provider("anthropic", stub)
    with pytest.raises(LLMError) as caught:
        await llm.generate(TASK, ReportNarrative)
    await llm.aclose()
    assert caught.value.code == code


async def test_mock_is_deterministic() -> None:
    first, usage = await MockProvider().generate(TASK, ReportNarrative)
    second, _ = await MockProvider().generate(TASK, ReportNarrative)
    assert first == second and usage.cost_usd == 0


def test_provider_selection() -> None:
    settings = Settings(_env_file=None)
    assert isinstance(build_provider(ProviderSettings(), settings), MockProvider)
    with pytest.raises(ConfigurationError, match="OPENAI_API_KEY"):
        build_provider(ProviderSettings(provider="openai", model="m"), settings)
    with pytest.raises(ConfigurationError, match="ANTHROPIC_API_KEY"):
        build_provider(ProviderSettings(provider="anthropic"), settings)
    # Sharing nothing means no model is called, whichever provider is selected.
    assert isinstance(
        build_provider(ProviderSettings(provider="ollama", share_level="none"), settings), MockProvider
    )


def test_catalog_never_contains_keys() -> None:
    settings = Settings(_env_file=None, openai_api_key="super-secret-value")
    text = json.dumps(provider_catalog(settings))
    assert "super-secret-value" not in text and '"configured": true' in text
