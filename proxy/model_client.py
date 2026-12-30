"""Upstream provider adapters. One module, independent classes: the OpenAI-compatible and the Anthropic
APIs are NOT assumed to be the same thing.

  OpenAICompatAdapter   llama.cpp (llama-server), LM Studio, Ollama /v1, OpenAI, OpenRouter, Groq, ...
                        translates Anthropic <-> OpenAI chat completions (anthropic_adapter / streaming)
  AnthropicAdapter      api.anthropic.com or any real Anthropic-compatible server: forwarded unchanged

Every upstream failure becomes an UpstreamError carrying the Anthropic error type and HTTP status the
client should see, with a message that names the real cause (host unreachable, model not found, no tool
support, context overflow...). Nothing is ever turned into a fake success.
"""
from __future__ import annotations

import json
import re
from typing import AsyncIterator, Optional, Tuple

import httpx

from . import anthropic_adapter as aa
from .streaming import openai_to_anthropic_sse


class UpstreamError(Exception):
    def __init__(self, status: int, kind: str, message: str):
        super().__init__(message)
        self.status, self.kind, self.message = status, kind, message

    def body(self) -> dict:
        return {"type": "error", "error": {"type": self.kind, "message": self.message}}


_CTX = re.compile(r"(?i)context (size|length|window)|exceed|too (long|many tokens)|n_ctx|maximum context")
_TOOLS = re.compile(r"(?i)tool|function call|jinja")
_MODEL = re.compile(r"(?i)model")


def is_llamacpp(cfg: dict) -> bool:
    return "llama" in f"{cfg.get('provider_id', '')} {cfg.get('provider_name', '')}".lower()


_CLOUD_HOSTS = ("openrouter.ai", "orcarouter.ai", "freepi.ai", "anthropic.com", "openai.com", "groq.com", "googleapis.com", "together.xyz",
                "deepseek.com", "mistral.ai", "fireworks.ai", "x.ai", "cerebras.ai")


def is_local(cfg: dict) -> bool:
    """A self-hosted model server (one GPU, one prompt cache): requests to it are best served one at a time."""
    base = (cfg.get("base_url") or "").lower()
    return bool(base) and not any(h in base for h in _CLOUD_HOSTS)


def classify(status: int, text: str, provider: str, model: str) -> UpstreamError:
    """HTTP status + upstream body -> the error Claude Code should see."""
    detail = text.strip()
    try:
        j = json.loads(detail)
        e = j.get("error") if isinstance(j, dict) else None
        detail = (e.get("message") if isinstance(e, dict) else e) or j.get("message") or j.get("detail") or detail
    except (ValueError, AttributeError):
        pass
    detail = str(detail)[:1500]
    who = f"{provider} upstream"
    if status in (401, 403):
        return UpstreamError(401, "authentication_error",
                             f"{who} rejected the credentials (HTTP {status}): {detail}. "
                             f"Check the API key saved for this provider in Tandem Settings.")
    if status == 402:
        return UpstreamError(402, "billing_error", f"{who}: billing or usage limit (HTTP 402): {detail}")
    if status == 404 and (_MODEL.search(detail) or not detail):
        return UpstreamError(404, "not_found_error", f"{who}: model '{model}' was not found (HTTP 404): {detail}")
    if status == 429:
        return UpstreamError(429, "rate_limit_error", f"{who} is rate limiting (HTTP 429): {detail}")
    if status in (400, 413, 422, 500) and _CTX.search(detail) and not _TOOLS.search(detail):
        # Claude Code recognises "prompt is too long" and compacts the conversation.
        return UpstreamError(400, "invalid_request_error",
                             f"prompt is too long: the request does not fit the upstream model's context "
                             f"window ({who}: {detail})")
    if status in (400, 500, 501) and _TOOLS.search(detail) and re.search(r"(?i)support|jinja|not allowed|invalid", detail):
        return UpstreamError(400, "invalid_request_error",
                             f"{who} does not support tool calling as configured: {detail}. "
                             f"Claude Code needs tool calls (for llama.cpp start llama-server with --jinja).")
    if status == 404:
        return UpstreamError(404, "not_found_error", f"{who}: endpoint not found (HTTP 404): {detail}. "
                                                     f"Check the base URL / port.")
    if status >= 500:
        return UpstreamError(502 if status != 503 else 529, "api_error" if status != 503 else "overloaded_error",
                             f"{who} failed (HTTP {status}): {detail}")
    return UpstreamError(400 if 400 <= status < 500 else 502, "invalid_request_error" if status < 500 else "api_error",
                         f"{who} refused the request (HTTP {status}): {detail}")


def connection_error(e: Exception, provider: str, url: str) -> UpstreamError:
    if isinstance(e, httpx.TimeoutException):
        kind = "timed out" if not isinstance(e, httpx.ConnectTimeout) else "did not accept a connection in time"
        return UpstreamError(504, "api_error", f"{provider} upstream at {url} {kind} ({type(e).__name__}). "
                                               f"Is the server running and the host/port right?")
    return UpstreamError(502, "api_error", f"Cannot reach the {provider} upstream at {url}: {e}. "
                                           f"Check that the server is running and the host/port are right.")


def lower_max_tokens(status: int, detail: str, asked) -> int:
    """The provider refused the reply length (each has its own limit, few say so in advance): the length to ask for
    instead, or 0 when that was not the problem."""
    if status not in (400, 422) or not isinstance(asked, int) or asked <= 8192:
        return 0
    if not re.search(r"(?i)max_(?:completion_|output_|new_)?tokens|max(?:imum)? (?:output|completion|new) tokens", detail or ""):
        return 0
    named = [int(n) for n in re.findall(r"\b\d{4,7}\b", (detail or "").replace(",", ""))]
    fits = [n for n in named if 1024 <= n < asked]
    if fits and not re.search(r"(?i)context", detail):
        return max(fits)
    return 32768 if asked > 32768 else 8192


class OpenAICompatAdapter:
    name = "openai"
    # What this adapter can deliver; 'tools' still depends on the server (llama.cpp needs --jinja).
    capabilities = {"streaming": True, "tools": True, "images": "if the model is multimodal",
                    "usage": "if the server reports it", "thinking": False, "count_tokens": "estimate"}

    def __init__(self, cfg: dict, api_key: str = "", client: Optional[httpx.AsyncClient] = None):
        self.cfg = cfg
        self.base = (cfg.get("base_url") or "").rstrip("/")
        self.provider = cfg.get("provider_name") or cfg.get("provider_id") or "upstream"
        self.model = cfg.get("model") or ""
        self.timeout = float(cfg.get("timeout") or 900)
        self.api_key = api_key
        self._client = client

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json", "Accept": "application/json"}
        h.update({k: str(v) for k, v in (self.cfg.get("headers") or {}).items()})
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    _limits: dict = {}                    # (base url, model) -> the longest reply it accepted being asked for

    def _cap(self, req: dict) -> None:
        n = self._limits.get((self.base, self.model))
        if n and (req.get("max_tokens") or 0) > n:
            req["max_tokens"] = n

    def _lower(self, req: dict, status: int, detail: str) -> bool:
        n = lower_max_tokens(status, detail, req.get("max_tokens")) if status != 200 else 0
        if n:
            req["max_tokens"] = self._limits[(self.base, self.model)] = n
        return bool(n)

    def _check(self):
        if not self.base:
            raise UpstreamError(503, "api_error", "No upstream is configured. Set the provider, host and port "
                                                  "in Tandem Settings > Local Coding Engine.")
        if not self.model:
            raise UpstreamError(400, "invalid_request_error", "No upstream model is configured. Pick a model in "
                                                              "Tandem Settings > Local Coding Engine.")
        if self.cfg.get("needs_key") and not self.api_key:
            raise UpstreamError(401, "authentication_error",
                                f"{self.provider} needs an API key and none is saved. Add it in Tandem Settings.")

    def client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=httpx.Timeout(self.timeout, connect=10.0))
        return self._client

    async def complete(self, body: dict) -> Tuple[dict, dict]:
        self._check()
        req = aa.to_openai_request(body, self.model, self.cfg.get("max_tokens_cap") or 32768, stream=False)
        if is_llamacpp(self.cfg):
            req["cache_prompt"] = True                    # reuse the KV cache for the shared prompt prefix
        url = self.base + "/chat/completions"
        self._cap(req)
        try:
            r = await self.client().post(url, json=req, headers=self._headers())
            while self._lower(req, r.status_code, r.text):
                r = await self.client().post(url, json=req, headers=self._headers())
        except httpx.HTTPError as e:
            raise connection_error(e, self.provider, self.base)
        if r.status_code != 200:
            raise classify(r.status_code, r.text, self.provider, self.model)
        try:
            data = r.json()
            return aa.to_anthropic_message(data, body.get("model") or self.model)
        except ValueError as e:
            raise UpstreamError(502, "api_error", f"{self.provider} upstream sent an unreadable reply: {e}")

    async def open_stream(self, body: dict, record: dict, is_disconnected=None) -> AsyncIterator[str]:
        """Sends the request and checks the status BEFORE the caller starts its 200 response, so a dead
        host, a wrong model or missing tool support reach Claude Code as a real HTTP error."""
        self._check()
        req = aa.to_openai_request(body, self.model, self.cfg.get("max_tokens_cap") or 32768, stream=True)
        if is_llamacpp(self.cfg):
            req["cache_prompt"] = True                    # reuse the KV cache for the shared prompt prefix
        url = self.base + "/chat/completions"
        client = self.client()
        self._cap(req)
        while True:
            try:
                resp = await client.send(client.build_request("POST", url, json=req, headers=self._headers()),
                                         stream=True)
            except httpx.HTTPError as e:
                raise connection_error(e, self.provider, self.base)
            if resp.status_code == 200:
                break
            text = (await resp.aread()).decode("utf-8", "replace")
            await resp.aclose()
            if not self._lower(req, resp.status_code, text):
                raise classify(resp.status_code, text, self.provider, self.model)

        async def gen():
            try:
                async for ev in openai_to_anthropic_sse(resp.aiter_lines(), body.get("model") or self.model,
                                                        record, is_disconnected=is_disconnected):
                    yield ev
            finally:
                await resp.aclose()             # closing the stream makes llama-server stop generating
        return gen()

    async def models(self) -> list:
        try:
            r = await self.client().get(self.base + "/models", headers=self._headers(), timeout=15)
        except httpx.HTTPError as e:
            raise connection_error(e, self.provider, self.base)
        if r.status_code != 200:
            raise classify(r.status_code, r.text, self.provider, self.model)
        data = r.json()
        items = data.get("data") or data.get("models") or []
        return [str(m.get("id") or m.get("name") or m.get("model")) for m in items if isinstance(m, dict)]

    async def aclose(self):
        if self._client is not None:
            await self._client.aclose()


class AnthropicAdapter:
    """Forwards Anthropic Messages requests unchanged (only the model and auth are replaced)."""
    name = "anthropic"
    capabilities = {"streaming": True, "tools": True, "images": True, "usage": True, "thinking": True,
                    "count_tokens": True}

    def __init__(self, cfg: dict, api_key: str = "", client: Optional[httpx.AsyncClient] = None):
        self.cfg = cfg
        self.base = (cfg.get("base_url") or "").rstrip("/")
        self.provider = cfg.get("provider_name") or "Anthropic"
        self.model = cfg.get("model") or ""
        self.timeout = float(cfg.get("timeout") or 900)
        self.api_key = api_key
        self._client = client

    _check = OpenAICompatAdapter._check
    client = OpenAICompatAdapter.client
    aclose = OpenAICompatAdapter.aclose

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json", "anthropic-version": "2023-06-01"}
        h.update({k: str(v) for k, v in (self.cfg.get("headers") or {}).items()})
        if self.api_key:
            h["x-api-key"] = self.api_key
        return h

    def _body(self, body: dict) -> dict:
        b = dict(body)
        b["model"] = self.model
        cap = int(self.cfg.get("max_tokens_cap") or 0)
        if cap and isinstance(b.get("max_tokens"), int):
            b["max_tokens"] = min(b["max_tokens"], cap)
        return b

    async def complete(self, body: dict) -> Tuple[dict, dict]:
        self._check()
        try:
            r = await self.client().post(self.base + "/messages", json=self._body(dict(body, stream=False)),
                                         headers=self._headers())
        except httpx.HTTPError as e:
            raise connection_error(e, self.provider, self.base)
        if r.status_code != 200:
            raise classify(r.status_code, r.text, self.provider, self.model)
        msg = r.json()
        u = msg.get("usage") or {}
        names = [b.get("name") for b in msg.get("content") or [] if b.get("type") == "tool_use"]
        return msg, {"tool_calls": names, "discarded": [], "usage_source": "usage" if u else "",
                     "input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"),
                     "finish_reason": msg.get("stop_reason")}

    async def open_stream(self, body: dict, record: dict, is_disconnected=None) -> AsyncIterator[str]:
        self._check()
        client = self.client()
        try:
            resp = await client.send(client.build_request("POST", self.base + "/messages",
                                                          json=self._body(dict(body, stream=True)),
                                                          headers=self._headers()), stream=True)
        except httpx.HTTPError as e:
            raise connection_error(e, self.provider, self.base)
        if resp.status_code != 200:
            text = (await resp.aread()).decode("utf-8", "replace")
            await resp.aclose()
            raise classify(resp.status_code, text, self.provider, self.model)

        async def gen():
            import time
            from .streaming import ToolCallBuffer, call_progress
            t0 = time.monotonic()
            tools, prog = ToolCallBuffer(), {}              # only to show the code live; the lines pass unchanged
            try:
                async for line in resp.aiter_lines():
                    if line.startswith("data:"):
                        try:
                            ev = json.loads(line[5:].strip())
                        except ValueError:
                            ev = {}
                        if record.get("ttft_ms") is None and ev.get("type") == "content_block_delta":
                            record["ttft_ms"] = int((time.monotonic() - t0) * 1000)
                        et, i = ev.get("type"), ev.get("index")
                        block, delta = ev.get("content_block") or {}, ev.get("delta") or {}
                        if et == "content_block_start" and block.get("type") == "tool_use":
                            tools.feed({"index": i, "function": {"name": block.get("name")}})
                            call_progress(record, tools, i, prog, force=True)
                        elif et == "content_block_delta" and delta.get("type") == "input_json_delta":
                            tools.feed({"index": i, "function": {"arguments": delta.get("partial_json") or ""}})
                            call_progress(record, tools, i, prog)
                        elif et == "content_block_stop":
                            call_progress(record, tools, i, prog, force=True)
                        u = (ev.get("message") or {}).get("usage") or ev.get("usage") or {}
                        if u.get("input_tokens") is not None:
                            record["input_tokens"] = u["input_tokens"]
                            record["usage_source"] = "usage"
                        if u.get("output_tokens") is not None:
                            record["output_tokens"] = u["output_tokens"]
                        if ev.get("type") == "message_delta":
                            record["stop_reason"] = (ev.get("delta") or {}).get("stop_reason")
                        if ev.get("type") == "error":
                            record.update(status="error", error=str((ev.get("error") or {}).get("message")))
                    yield line + "\n"
                record.setdefault("status", "ok")
                if record.get("status") == "running":
                    record["status"] = "ok"
            finally:
                await resp.aclose()
        return gen()

    async def models(self) -> list:
        try:
            r = await self.client().get(self.base + "/models", headers=self._headers(), timeout=15)
        except httpx.HTTPError as e:
            raise connection_error(e, self.provider, self.base)
        if r.status_code != 200:
            raise classify(r.status_code, r.text, self.provider, self.model)
        return [m.get("id") for m in r.json().get("data") or []]


ADAPTERS = {"openai": OpenAICompatAdapter, "anthropic": AnthropicAdapter}


def make_adapter(cfg: dict, api_key: str = "", client=None):
    cls = ADAPTERS.get(cfg.get("adapter") or "openai")
    if cls is None:
        raise UpstreamError(400, "invalid_request_error",
                            f"Unsupported upstream adapter '{cfg.get('adapter')}' (supported: {', '.join(ADAPTERS)})")
    return cls(cfg, api_key, client)
