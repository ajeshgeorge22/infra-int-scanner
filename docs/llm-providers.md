# Language model providers

A model is optional. It writes the executive summary and suggests connections between findings. It never produces a
measurement, finding or priority; see [decision 3](decisions/0003-rules-find-models-explain.md).

Choose the provider on the **Model settings** page. Keys are read from `.env` only.

| Provider | Setup in `.env` | Data leaves your machine |
|---|---|---|
| Mock (default) | Nothing | No |
| Ollama | `OLLAMA_BASE_URL`, `OLLAMA_MODEL` | No, if Ollama runs locally |
| OpenAI | `OPENAI_API_KEY`, and `OPENAI_MODEL` or a model in the dashboard | Yes |
| Anthropic | `ANTHROPIC_API_KEY`, optionally `ANTHROPIC_MODEL` | Yes |

After changing `.env`, run `scripts/platform up` again, choose the provider, and use **Test**. The test sends no scan data.

> Live calls to OpenAI, Anthropic and Ollama have not been verified yet, because no credentials or local model were
> available during development. Requests, limits and error handling are tested against a local HTTP stand-in.

## Notes

- **Mock** returns fixed text built from the findings. Tests and the demo use it.
- **Ollama** must listen on an address that containers can reach. On Linux set `OLLAMA_HOST=0.0.0.0` for the Ollama
  service and check your firewall. Pull the model first, for example `ollama pull llama3.1:8b`.
- **OpenAI** has no default model, because model names change often.
- **Anthropic** uses `claude-opus-5-6` by default. This model needs 30-day data retention, so an organization with zero
  data retention must choose another one, such as `claude-opus-5-5`. If the model declines a request, the API may
  answer with a fallback model.
- Subscriptions such as ChatGPT or Claude do not include API access. An API key and separate billing are needed.

## What is sent

| Setting | The model receives |
|---|---|
| Nothing | No request is made |
| Findings and measured values (default) | Finding titles, facts, numbers, component names, evidence titles |
| Findings and redacted log samples | The same, plus a few log lines after redaction |

Credentials, addresses of your systems, complete logs and blueprint files are never sent. Component names are sent, so
consider whether they are confidential.

## Limits and cost

`LLM_TIMEOUT_SECONDS` and `LLM_MAX_OUTPUT_TOKENS` apply to each call, and temporary errors are retried a limited number
of times. Each report shows calls, tokens and an estimated cost. Prices are known for current Anthropic models; for
others the cost is shown as unknown unless you list them in a YAML file and set `LLM_PRICES_FILE`:

```yaml
my-model: { input: 1.0, output: 4.0 } # USD per million tokens
```

## Developing with Claude Code in VS Code

Claude Code is a development tool. It is not connected to this application and does not provide a model for it.

1. Install the **Claude Code** extension in VS Code and sign in.
2. Open this repository. Claude Code reads [CLAUDE.md](../CLAUDE.md), which lists conventions and test commands.
3. Ask for a change and review the diff before accepting it.

The application still needs its own `ANTHROPIC_API_KEY` in `.env` to use Anthropic models. The two are billed separately.
