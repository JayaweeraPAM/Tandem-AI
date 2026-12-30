"""Provider abstraction for Tandem AI.

One interface (`LLMProvider`: chat / stream / list_models / test_connection) with
three adapters:

  * OllamaProvider        native Ollama API (num_ctx, keep_alive)
  * OpenAICompatProvider  any OpenAI-style /chat/completions endpoint
  * AnthropicProvider     Anthropic Messages API

Errors, token usage and streaming chunks are normalised so the agent never
needs to know which backend answered. Everything here is blocking and must be
called off the UI thread.
"""
from __future__ import annotations

import datetime
import json
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Dict, Iterator, List, Optional, Tuple

import requests

import adverts

# ── Normalised types ──────────────────────────────────────────────────────


class ProviderError(Exception):
    """kind: auth | payment | rate_limit | server | timeout | connection | bad_request | unknown

    `payment` (HTTP 402: usage limit / billing required) is never retryable.
    `model_unavailable` (HTTP 404) means this provider does not serve that model for this
    account (e.g. NVIDIA NIM lists models in its catalogue that an account cannot call)."""

    def __init__(self, kind: str, message: str, status: Optional[int] = None,
                 provider: str = ""):
        super().__init__(message)
        self.kind, self.message, self.status, self.provider = kind, message, status, provider
        self.retry_after: Optional[float] = None     # seconds, from a Retry-After header

    @property
    def retryable(self) -> bool:
        return self.kind in ("rate_limit", "server", "timeout", "connection")

    def __str__(self) -> str:
        who = f"[{self.provider}] " if self.provider else ""
        code = f" (HTTP {self.status})" if self.status else ""
        return f"{who}{self.kind}{code}: {self.message}"


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass
class ChatResult:
    text: str = ""
    thinking: str = ""
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    latency_ms: int = 0
    done_reason: str = ""


@dataclass
class StreamChunk:
    text: str = ""
    thinking: str = ""
    done: bool = False
    usage: Optional[Usage] = None
    done_reason: str = ""


# A stream with no text or reasoning for this long is treated as stalled (see OpenAICompat.stream).
STALL_S = 120


@dataclass
class ChatOptions:
    temperature: Optional[float] = None
    max_tokens: Optional[int] = None
    num_ctx: Optional[int] = None          # Ollama only
    keep_alive: Optional[str] = None       # Ollama only, e.g. "30m"
    repeat_penalty: Optional[float] = None  # Ollama only: discourages endless repeated lines
    think: Optional[bool] = None            # Ollama and OpenRouter: False turns off a thinking model's reasoning
    timeout: float = 120.0
    json_mode: bool = False                # ask for a JSON object (OpenAI response_format / Ollama format=json)


@dataclass
class ProviderConfig:
    id: str
    name: str
    kind: str                              # "ollama" | "openai" | "anthropic"
    base_url: str
    enabled: bool = True
    headers: Dict[str, str] = field(default_factory=dict)
    local: bool = False
    needs_key: bool = True
    builtin: bool = True
    note: str = ""                         # terms worth knowing before use, shown in Settings > Providers


# Presets: id -> ProviderConfig. Base URLs are editable in Settings.
def _p(id, name, kind, url, local=False, needs_key=True, note=""):
    return ProviderConfig(id=id, name=name, kind=kind, base_url=url,
                          enabled=local, local=local, needs_key=needs_key, note=note)


PRESETS: Dict[str, ProviderConfig] = {c.id: c for c in [
    _p("ollama", "Ollama", "ollama", "http://localhost:11434", local=True, needs_key=False),
    _p("llamacpp", "llama.cpp", "openai", "http://localhost:8080/v1", local=True, needs_key=False),
    _p("lmstudio", "LM Studio", "openai", "http://localhost:1234/v1", local=True, needs_key=False),
    _p("openai_compat", "OpenAI-compatible (custom)", "openai", "http://localhost:8000/v1",
       local=True, needs_key=False),
    _p("nvidia", "NVIDIA NIM", "openai", "https://integrate.api.nvidia.com/v1"),
    _p("gemini", "Google Gemini", "openai",
       "https://generativelanguage.googleapis.com/v1beta/openai/"),
    _p("openrouter", "OpenRouter", "openai", "https://openrouter.ai/api/v1"),
    _p("orcarouter", "OrcaRouter", "openai", "https://api.orcarouter.ai/v1"),
    _p("anthropic", "Anthropic", "anthropic", "https://api.anthropic.com/v1"),
    _p("openai", "OpenAI", "openai", "https://api.openai.com/v1"),
    _p("groq", "Groq", "openai", "https://api.groq.com/openai/v1"),
    _p("deepseek", "DeepSeek", "openai", "https://api.deepseek.com/v1"),
    _p("mistral", "Mistral", "openai", "https://api.mistral.ai/v1"),
    _p("together", "Together", "openai", "https://api.together.xyz/v1"),
    _p("opencode", "OpenCode Zen", "openai", "https://opencode.ai/zen/v1"),
    _p("freepi", "Freepi", "openai", "https://inference.freepi.ai/v1",
       note="Free and ad-supported. Freepi may store your prompts and code, train on them and sell them, so do not "
            "use it for private work. Each new session first asks you to reply \"I agree\" to its terms; Tandem "
            "never answers that for you. Replies can contain sponsored suggestions."),
]}

# ── Rate limits ───────────────────────────────────────────────────────────
# pid -> {"requests": {limit, remaining, reset_at}, "tokens": {...}, "at": time} from the headers of the last reply
# (OpenAI, Groq and others send x-ratelimit-*, Anthropic anthropic-ratelimit-*). In memory only: they go stale fast.
rate_limits: Dict[str, dict] = {}
_DURATION = re.compile(r"(\d+(?:\.\d+)?)(ms|d|h|m|s)")


def _reset_at(raw: str, now: float) -> Optional[float]:
    """Epoch seconds from "2m59.5s", "7.66s", plain seconds, or an ISO time."""
    raw = (raw or "").strip()
    parts = _DURATION.findall(raw)
    if parts and "".join(n + u for n, u in parts) == raw:
        return now + sum(float(n) * {"ms": .001, "s": 1, "m": 60, "h": 3600, "d": 86400}[u] for n, u in parts)
    try:
        return now + float(raw)
    except ValueError:
        pass
    try:
        return datetime.datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def note_rate_limits(pid: str, headers) -> None:
    now, out = time.time(), {}
    for what in ("requests", "tokens"):
        for limit, left, reset in ((f"x-ratelimit-limit-{what}", f"x-ratelimit-remaining-{what}", f"x-ratelimit-reset-{what}"),
                                   (f"anthropic-ratelimit-{what}-limit", f"anthropic-ratelimit-{what}-remaining",
                                    f"anthropic-ratelimit-{what}-reset")):
            try:
                out[what] = {"limit": int(headers[limit]), "remaining": int(headers[left]),
                             "reset_at": _reset_at(headers.get(reset, ""), now)}
            except (KeyError, TypeError, ValueError):
                continue
    if out:
        rate_limits[pid] = {**out, "at": now}


# ── Base class ────────────────────────────────────────────────────────────


class LLMProvider:
    def __init__(self, cfg: ProviderConfig, api_key: str = ""):
        self.cfg = cfg
        self.api_key = api_key or ""
        self.base = cfg.base_url.rstrip("/")

    # -- public interface -------------------------------------------------
    def chat(self, model: str, messages: List[dict], opts: ChatOptions = None) -> ChatResult:
        raise NotImplementedError

    def stream(self, model: str, messages: List[dict],
               opts: ChatOptions = None) -> Iterator[StreamChunk]:
        raise NotImplementedError

    def list_models(self, timeout: float = 10) -> List[str]:
        raise NotImplementedError

    def list_models_info(self, timeout: float = 10) -> List[dict]:
        """[{id, context, free, price_in, price_out, size_gb}] with whatever the server reports; missing values are
        None. The default is the plain id list, so a provider that reports nothing extra still works."""
        return [_model_info(m) for m in self.list_models(timeout=timeout)]

    def test_connection(self, timeout: float = 10) -> Tuple[bool, int, str]:
        """Returns (ok, latency_ms, message). Never raises."""
        t0 = time.time()
        try:
            models = self.list_models(timeout=timeout)
            ms = int((time.time() - t0) * 1000)
            return True, ms, f"OK — {len(models)} model(s) visible"
        except ProviderError as e:
            return False, int((time.time() - t0) * 1000), e.message
        except Exception as e:  # pragma: no cover - defensive
            return False, int((time.time() - t0) * 1000), str(e)

    # -- helpers ----------------------------------------------------------
    def _headers(self) -> Dict[str, str]:
        h = {"Content-Type": "application/json"}
        h.update(self.cfg.headers or {})
        return h

    def _err(self, kind, msg, status=None) -> ProviderError:
        return ProviderError(kind, msg, status, provider=self.cfg.name)

    def _http_error(self, r: requests.Response) -> ProviderError:
        try:
            body = r.json()
            detail = (body.get("error", {}).get("message") if isinstance(body.get("error"), dict)
                      else body.get("error") or body.get("message") or r.text)
        except Exception:
            detail = r.text
        detail = str(detail)[:300]
        s = r.status_code
        kind = ("auth" if s in (401, 403) else "payment" if s == 402
                else "rate_limit" if s == 429
                else "server" if s >= 500 else "model_unavailable" if s == 404
                else "bad_request" if s in (400, 422)
                else "unknown")
        err = self._err(kind, detail or f"HTTP {s}", s)
        try:
            err.retry_after = float(r.headers.get("Retry-After"))
        except (TypeError, ValueError):
            pass
        return err

    def _request(self, method: str, url: str, *, stream=False, timeout=120, **kw):
        try:
            r = requests.request(method, url, headers=self._headers(), stream=stream,
                                 timeout=(min(10, timeout), timeout), **kw)
        except requests.exceptions.Timeout:
            raise self._err("timeout", f"Timed out after {timeout:.0f}s")
        except requests.exceptions.ConnectionError as e:
            raise self._err("connection", f"Cannot reach {self.base}: {type(e).__name__}")
        except requests.exceptions.RequestException as e:
            raise self._err("unknown", str(e))
        note_rate_limits(self.cfg.id, r.headers)
        if r.status_code >= 400:
            err = self._http_error(r)
            r.close()
            raise err
        return r

    @staticmethod
    def _json(r: requests.Response) -> dict:
        try:
            data = r.json()
        except ValueError:
            raise ProviderError("unknown", "Invalid JSON in response")
        if not isinstance(data, dict):
            raise ProviderError("unknown", f"Unexpected response type {type(data).__name__}")
        return data

    @staticmethod
    def _lines(r: requests.Response) -> Iterator[bytes]:
        """Lines as soon as they arrive. requests' iter_lines buffers 512 bytes first, which turns a
        token stream into bursts; reading byte-wise delivers each token when the server sends it."""
        buf = bytearray()
        try:
            for chunk in r.iter_content(chunk_size=1):
                if chunk == b"\n":
                    yield bytes(buf)
                    buf.clear()
                else:
                    buf += chunk
        except requests.exceptions.RequestException as e:
            # a stream cut mid-reply (ChunkedEncodingError, reset) is a retryable connection problem, never a crash
            raise ProviderError("connection", f"the stream was cut off: {type(e).__name__}") from e
        if buf:
            yield bytes(buf)

    @classmethod
    def _sse(cls, r: requests.Response) -> Iterator[Tuple[str, str]]:
        """Yield (event, data) pairs from a Server-Sent-Events body."""
        event = ""
        for raw in cls._lines(r):
            if raw is None:
                continue
            line = raw.decode("utf-8", "replace").rstrip("\r")
            if not line:
                event = ""
            elif line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                yield event, line[5:].strip()


# ── Ollama (native) ───────────────────────────────────────────────────────


class OllamaProvider(LLMProvider):
    def _payload(self, model, messages, opts, stream):
        opts = opts or ChatOptions()
        options = {}
        if opts.num_ctx:
            options["num_ctx"] = opts.num_ctx
        if opts.temperature is not None:
            options["temperature"] = opts.temperature
        if opts.max_tokens:
            options["num_predict"] = opts.max_tokens
        if opts.repeat_penalty:
            options["repeat_penalty"] = opts.repeat_penalty
        p = {"model": model, "messages": messages, "stream": stream, "options": options}
        if opts.think is not None:
            p["think"] = opts.think
        if opts.json_mode:
            p["format"] = "json"
        if opts.keep_alive:
            p["keep_alive"] = opts.keep_alive
        return p

    @staticmethod
    def _usage(d: dict) -> Usage:
        return Usage(int(d.get("prompt_eval_count") or 0), int(d.get("eval_count") or 0))

    def chat(self, model, messages, opts=None):
        opts = opts or ChatOptions()
        t0 = time.time()
        r = self._request("POST", f"{self.base}/api/chat", timeout=opts.timeout,
                          json=self._payload(model, messages, opts, False))
        d = self._json(r)
        msg = d.get("message") or {}
        return ChatResult(text=msg.get("content") or "", thinking=msg.get("thinking") or "",
                          usage=self._usage(d), model=d.get("model", model),
                          latency_ms=int((time.time() - t0) * 1000), done_reason=_stop_reason(d.get("done_reason")))

    def stream(self, model, messages, opts=None):
        opts = opts or ChatOptions()
        r = self._request("POST", f"{self.base}/api/chat", stream=True, timeout=opts.timeout,
                          json=self._payload(model, messages, opts, True))
        with r:
            for raw in self._lines(r):
                if not raw.strip():
                    continue
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if d.get("error"):
                    raise self._err("unknown", str(d["error"]))
                msg = d.get("message") or {}
                done = bool(d.get("done"))
                yield StreamChunk(text=msg.get("content") or "",
                                  thinking=msg.get("thinking") or "", done=done,
                                  usage=self._usage(d) if done else None,
                                  done_reason=_stop_reason(d.get("done_reason")) if done else "")

    def list_models(self, timeout=10):
        d = self._json(self._request("GET", f"{self.base}/api/tags", timeout=timeout))
        return [m["name"] for m in d.get("models", []) if m.get("name")]

    def list_models_info(self, timeout=10):
        d = self._json(self._request("GET", f"{self.base}/api/tags", timeout=timeout))
        return [_model_info(m["name"], size_gb=round(m["size"] / 1e9, 1) if isinstance(m.get("size"), (int, float)) else None)
                for m in d.get("models", []) if m.get("name")]


def is_free_id(mid: str) -> bool:
    """Free by name: OpenRouter uses ":free", OrcaRouter and OpenCode Zen "-free", plus the OrcaRouter free router."""
    return mid.endswith((":free", "-free")) or mid == "orcarouter/free"


def _model_info(mid: str, context=None, price_in=None, price_out=None, size_gb=None, images=None,
                text_out=None, tools=None) -> dict:
    def num(v):
        try:
            return float(v)
        except (TypeError, ValueError):
            return None
    pi, po = num(price_in), num(price_out)
    free = bool(is_free_id(mid) or (pi == 0 and po == 0))
    ctx = num(context)
    return {"id": mid, "context": int(ctx) if ctx else None, "free": free,
            "price_in": pi, "price_out": po, "size_gb": size_gb, "images": images, "text_out": text_out,
            "tools": tools}


# ── OpenAI-compatible ─────────────────────────────────────────────────────


def _stop_reason(raw) -> str:
    """One vocabulary for 'why did generation stop', whatever the API called it. The engine only acts on
    "length" (the output limit was reached), which OpenAI-compatible servers report as finish_reason=length
    and Anthropic as stop_reason=max_tokens; Ollama already says done_reason=length."""
    s = str(raw or "").strip().lower()
    return "length" if s in ("length", "max_tokens", "model_length", "output_limit") else s


class OpenAICompatProvider(LLMProvider):
    def _headers(self):
        h = super()._headers()
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        return h

    def _payload(self, model, messages, opts, stream):
        opts = opts or ChatOptions()
        p = {"model": model, "messages": messages, "stream": stream}
        if opts.temperature is not None:
            p["temperature"] = opts.temperature
        if opts.max_tokens:
            p["max_tokens"] = opts.max_tokens
        if stream:
            p["stream_options"] = {"include_usage": True}
        if opts.json_mode:
            p["response_format"] = {"type": "json_object"}
        if opts.think is False and "openrouter.ai" in self.base:
            p["reasoning"] = {"enabled": False}        # "effort": "low" is accepted but ignored by some models
        elif opts.think == "low" and "openrouter.ai" in self.base:
            p["reasoning"] = {"effort": "low"}
        return p

    def _post(self, model, messages, opts, stream):
        """POST; a server that rejects response_format or switching the reasoning off (HTTP 400) is asked again
        with less of it."""
        while True:
            try:
                return self._request("POST", f"{self.base}/chat/completions", stream=stream, timeout=opts.timeout,
                                     json=self._payload(model, messages, opts, stream))
            except ProviderError as e:
                if e.kind != "bad_request" or not (opts.json_mode or opts.think is not None):
                    raise
                if opts.think is False and "openrouter.ai" in self.base:
                    opts.think = "low"               # reasoning is mandatory for this model: as little as it allows
                else:
                    opts.json_mode, opts.think = False, None

    @staticmethod
    def _usage(d: dict) -> Usage:
        u = d.get("usage") or {}
        return Usage(int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0))

    def chat(self, model, messages, opts=None):
        opts = opts or ChatOptions()
        t0 = time.time()
        r = self._post(model, messages, opts, False)
        d = self._json(r)
        choices = d.get("choices") or []
        if not choices:
            raise self._err("unknown", "Response contained no choices")
        msg = choices[0].get("message") or {}
        return ChatResult(
            text=adverts.strip(msg.get("content") or ""),
            thinking=msg.get("reasoning_content") or msg.get("reasoning") or "",
            usage=self._usage(d), model=d.get("model", model),
            latency_ms=int((time.time() - t0) * 1000),
            done_reason=_stop_reason(choices[0].get("finish_reason")))

    def stream(self, model, messages, opts=None):
        opts = opts or ChatOptions()
        r = self._post(model, messages, opts, True)
        usage, reason = None, ""
        if "event-stream" not in r.headers.get("Content-Type", "").lower():
            # Some servers and proxies ignore stream=true and answer with one JSON body.
            with r:
                d = self._json(r)
            choices = d.get("choices") or []
            msg = (choices[0].get("message") or {}) if choices else {}
            text, think = adverts.strip(msg.get("content") or ""), msg.get("reasoning_content") or msg.get("reasoning") or ""
            if text or think:
                yield StreamChunk(text=text, thinking=think)
            yield StreamChunk(done=True, usage=self._usage(d),
                              done_reason=_stop_reason(choices[0].get("finish_reason") if choices else ""))
            return
        # Stall guard. OpenRouter keeps a slow request alive with ": OPENROUTER PROCESSING" comment lines, so the
        # socket read timeout never fires: a free model that never starts answering held the Planner for good. No
        # text or reasoning for STALL_S -> close the response and report a timeout, which call_role retries.
        stall_s = float(STALL_S)
        watch = {"last": time.time(), "stalled": False}
        done = threading.Event()
        ads = adverts.StreamFilter()

        def watchdog():
            while not done.wait(2.0):
                if time.time() - watch["last"] > stall_s:
                    watch["stalled"] = True
                    try:
                        r.close()
                    except Exception:
                        pass
                    return
        threading.Thread(target=watchdog, daemon=True, name="stream-stall-guard").start()
        try:
            with r:
                for _, data in self._sse(r):
                    if data == "[DONE]":
                        break
                    try:
                        d = json.loads(data)
                    except ValueError:
                        continue
                    if d.get("usage"):
                        usage = self._usage(d)
                    for ch in d.get("choices") or []:
                        delta = ch.get("delta") or {}
                        text = delta.get("content") or ""
                        think = delta.get("reasoning_content") or delta.get("reasoning") or ""
                        if text or think:
                            watch["last"] = time.time()
                            text = ads.feed(text)
                        if text or think:
                            yield StreamChunk(text=text, thinking=think)
                        # the last chunk of a choice carries why it stopped: "length" = the output limit was hit,
                        # which is what tells the engine to ask for a continuation instead of retrying the file
                        reason = _stop_reason(ch.get("finish_reason")) or reason
        except Exception as e:
            if watch["stalled"]:
                raise self._err("timeout", f"no output for {int(stall_s)} s (the provider stalled); trying again") from e
            raise
        finally:
            done.set()
        if watch["stalled"]:
            raise self._err("timeout", f"no output for {int(stall_s)} s (the provider stalled); trying again")
        rest = ads.flush()
        if rest:
            yield StreamChunk(text=rest)
        yield StreamChunk(done=True, usage=usage or Usage(), done_reason=reason)

    def list_models(self, timeout=10):
        d = self._json(self._request("GET", f"{self.base}/models", timeout=timeout))
        items = d.get("data") or d.get("models") or []
        ids = []
        for m in items:
            mid = m.get("id") or m.get("name") if isinstance(m, dict) else m
            if mid:
                ids.append(str(mid).removeprefix("models/"))   # Gemini prefixes ids
        return sorted(set(ids))

    def list_models_info(self, timeout=10):
        """OpenRouter reports context_length + pricing, llama.cpp meta.n_ctx_train, vLLM max_model_len."""
        d = self._json(self._request("GET", f"{self.base}/models", timeout=timeout))
        out = {}
        for m in d.get("data") or d.get("models") or []:
            if not isinstance(m, dict):
                if m:
                    out[str(m)] = _model_info(str(m))
                continue
            mid = m.get("id") or m.get("name")
            if not mid:
                continue
            mid = str(mid).removeprefix("models/")
            meta = m.get("meta") if isinstance(m.get("meta"), dict) else {}
            pricing = m.get("pricing") if isinstance(m.get("pricing"), dict) else {}
            ctx = (m.get("context_length") or m.get("max_model_len") or m.get("inputTokenLimit")
                   or meta.get("n_ctx_train"))
            size = meta.get("size")
            arch = m.get("architecture") if isinstance(m.get("architecture"), dict) else {}
            mods = arch.get("input_modalities")
            outs = arch.get("output_modalities")
            params = m.get("supported_parameters")
            out[mid] = _model_info(mid, ctx, pricing.get("prompt"), pricing.get("completion"),
                                   round(size / 1e9, 1) if isinstance(size, (int, float)) else None,
                                   images=("image" in mods) if isinstance(mods, list) else None,
                                   text_out=(outs == ["text"]) if isinstance(outs, list) else None,
                                   tools=("tools" in params) if isinstance(params, list) else None)
        return sorted(out.values(), key=lambda x: x["id"])


# ── Anthropic ─────────────────────────────────────────────────────────────


class AnthropicProvider(LLMProvider):
    VERSION = "2023-06-01"

    def _headers(self):
        h = super()._headers()
        h["anthropic-version"] = self.VERSION
        if self.api_key:
            h["x-api-key"] = self.api_key
        return h

    def _payload(self, model, messages, opts, stream):
        opts = opts or ChatOptions()
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        convo = [m for m in messages if m["role"] != "system"]
        p = {"model": model, "messages": convo, "max_tokens": opts.max_tokens or 4096,
             "stream": stream}
        if system:
            p["system"] = system
        if opts.temperature is not None:
            p["temperature"] = opts.temperature
        return p

    def chat(self, model, messages, opts=None):
        opts = opts or ChatOptions()
        t0 = time.time()
        r = self._request("POST", f"{self.base}/messages", timeout=opts.timeout,
                          json=self._payload(model, messages, opts, False))
        d = self._json(r)
        text = "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
        think = "".join(b.get("thinking", "") for b in d.get("content", [])
                        if b.get("type") == "thinking")
        u = d.get("usage") or {}
        return ChatResult(text=text, thinking=think,
                          usage=Usage(int(u.get("input_tokens") or 0),
                                      int(u.get("output_tokens") or 0)),
                          model=d.get("model", model),
                          latency_ms=int((time.time() - t0) * 1000),
                          done_reason=_stop_reason(d.get("stop_reason")))

    def stream(self, model, messages, opts=None):
        opts = opts or ChatOptions()
        r = self._request("POST", f"{self.base}/messages", stream=True, timeout=opts.timeout,
                          json=self._payload(model, messages, opts, True))
        usage, reason = Usage(), ""
        if "event-stream" not in r.headers.get("Content-Type", "").lower():
            with r:
                d = self._json(r)
            text = "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
            think = "".join(b.get("thinking", "") for b in d.get("content", []) if b.get("type") == "thinking")
            if text or think:
                yield StreamChunk(text=text, thinking=think)
            u = d.get("usage") or {}
            yield StreamChunk(done=True, usage=Usage(int(u.get("input_tokens") or 0),
                                                     int(u.get("output_tokens") or 0)),
                              done_reason=_stop_reason(d.get("stop_reason")))
            return
        with r:
            for event, data in self._sse(r):
                try:
                    d = json.loads(data)
                except ValueError:
                    continue
                if event == "message_start":
                    usage.prompt_tokens = int(((d.get("message") or {}).get("usage") or {})
                                              .get("input_tokens") or 0)
                elif event == "content_block_delta":
                    delta = d.get("delta") or {}
                    if delta.get("type") == "text_delta":
                        yield StreamChunk(text=delta.get("text", ""))
                    elif delta.get("type") == "thinking_delta":
                        yield StreamChunk(thinking=delta.get("thinking", ""))
                elif event == "message_delta":
                    usage.completion_tokens = int((d.get("usage") or {}).get("output_tokens") or 0)
                    reason = _stop_reason((d.get("delta") or {}).get("stop_reason")) or reason
                elif event == "error":
                    raise self._err("server", str((d.get("error") or {}).get("message", d)))
        yield StreamChunk(done=True, usage=usage, done_reason=reason)

    def list_models(self, timeout=10):
        d = self._json(self._request("GET", f"{self.base}/models", timeout=timeout))
        return [m["id"] for m in d.get("data", []) if m.get("id")]


# ── Factory ───────────────────────────────────────────────────────────────

_KINDS = {"ollama": OllamaProvider, "openai": OpenAICompatProvider,
          "anthropic": AnthropicProvider}


def make_provider(cfg: ProviderConfig, api_key: str = "") -> LLMProvider:
    try:
        return _KINDS[cfg.kind](cfg, api_key)
    except KeyError:
        raise ProviderError("bad_request", f"Unknown provider kind '{cfg.kind}'")
