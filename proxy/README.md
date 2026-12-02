# Tandem proxy

An Anthropic-compatible Messages API that Tandem runs for its Claude Code coding engine and forwards to
the model provider chosen in **Settings › Coding Engine** (llama.cpp first).

```
Claude Code CLI ──► http://127.0.0.1:8082/v1  (this proxy) ──► upstream (llama.cpp / OpenAI-compatible / Anthropic)
```

## Fixed endpoint

`HOST = 127.0.0.1`, `PORT = 8082`, `BASE_URL = http://127.0.0.1:8082/v1` are constants in `config.py`.
They are not settings. The proxy binds to localhost only. If 8082 is taken, it exits with code 2 and names
the program that holds the port. It never picks another port. If Tandem's proxy is already running, a
second start exits with code 3, and Tandem reuses the running one.

## Files

| file | role |
|---|---|
| `config.py` | constants; reads the upstream from `%APPDATA%\TandemAI\proxy\upstream.json` (written by Tandem, no secrets, hot-reloaded) |
| `anthropic_adapter.py` | Anthropic ⇄ OpenAI request/response translation on plain dicts |
| `streaming.py` | OpenAI SSE → Anthropic SSE (buffered tool-call JSON, keep-alive pings, error events) |
| `model_client.py` | upstream adapters (`openai`, `anthropic`) and error classification |
| `health.py` | `/health` payload and the request log the Model Monitor reads |
| `server.py` | the FastAPI app |
| `start_proxy.py` | entry point (`python proxy/start_proxy.py`) |

## Security

* Every route except `/health` needs the token Tandem issues to its Claude Code sessions (`x-api-key` or
  `Bearer`). It is generated once and kept in Windows Credential Manager (`TandemAI/tandem_proxy_client`).
  Other local programs cannot use the user's upstream credentials through this port.
* Upstream API keys are read from Credential Manager by the proxy itself. They never pass through argv,
  environment variables, logs or the Model Monitor.
* The request log holds metadata only (timings, token counts, tool names, errors), never prompts.

## Capabilities and limits

* OpenAI-compatible upstreams: text, streaming, tool calls, images (if the model accepts them), usage from
  `usage` or llama.cpp `timings`. Thinking blocks are not forwarded. `count_tokens` is a chars/4 estimate.
  For llama.cpp, tool calling needs `llama-server --jinja`. Without it, the proxy reports "does not
  support tool calling" rather than pretending.
* Context overflow is reported as `prompt is too long: …`, which Claude Code understands (it compacts).
* When the client disconnects, the upstream stream is closed, so llama-server stops generating.

## Routes

`POST /v1/messages`, `POST /v1/messages/count_tokens`, `GET /v1/models`, `GET /health`,
`GET /tandem/status`, `GET /tandem/events?after=N`, `POST /tandem/test[?probe=1]`, `POST /tandem/shutdown`.

Adapted from the `claude-code-proxy` project in this folder. That project's conversion lessons are kept;
its configuration (`.env`, `0.0.0.0`, a configurable port) is not used.
