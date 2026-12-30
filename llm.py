"""Glue between settings, secrets and provider adapters.

Everything here blocks on the network: call from worker threads only.
"""
import random
import threading
import re
import time
from typing import Dict, List, Tuple

import free_models
import provider_usage
import redact
import secrets_store
import settings
from monitor import bus, estimate_tokens
from providers import (ChatResult, LLMProvider, ProviderConfig, ProviderError, Usage,
                       make_provider)

# pid -> ("ok" | "fail", latency_ms, message). In-memory; drives the status dots.
status: Dict[str, Tuple[str, int, str]] = {}
_lock = threading.Lock()


def configs() -> Dict[str, ProviderConfig]:
    return settings.get().provider_configs()


def get_provider(pid: str) -> LLMProvider:
    cfg = configs().get(pid)
    if cfg is None:
        raise ProviderError("bad_request", f"Unknown provider '{pid}'")
    return make_provider(cfg, secrets_store.get_key(pid))


def test_connection(pid: str) -> Tuple[bool, int, str]:
    cfg = configs().get(pid)
    if cfg and cfg.needs_key and not secrets_store.has_key(pid):
        res = (False, 0, "No API key saved")
    else:
        try:
            res = get_provider(pid).test_connection()
        except ProviderError as e:
            res = (False, 0, e.message)
    res = (res[0], res[1], redact.redact(res[2]))
    with _lock:
        status[pid] = ("ok" if res[0] else "fail", res[1], res[2])
    return res


def fetch_models(pid: str) -> List[str]:
    """Live fetch; caches on success. Raises ProviderError."""
    models = get_provider(pid).list_models()
    settings.get().cache_models(pid, models)
    with _lock:
        status[pid] = ("ok", status.get(pid, ("", 0, ""))[1], f"{len(models)} models")
    return models


def fetch_models_info(pid: str) -> List[dict]:
    """Live fetch with metadata (context length, price, size where the server reports them). Also refreshes the
    id cache, so a model the server just loaded shows up everywhere. Raises ProviderError."""
    info = get_provider(pid).list_models_info()
    settings.get().cache_models(pid, [m["id"] for m in info])
    with _lock:
        status[pid] = ("ok", status.get(pid, ("", 0, ""))[1], f"{len(info)} models")
    return info


def models_for(pid: str) -> List[str]:
    return settings.get().cached_models(pid)


def status_color(pid: str) -> str:
    """grey = disabled / untested, green = last test ok, red = last test failed."""
    cfg = configs().get(pid)
    if not cfg or not cfg.enabled:
        return "#6B6B75"
    s = status.get(pid)
    return "#6B6B75" if not s else ("#30D158" if s[0] == "ok" else "#FF453A")


# ── Role calls ────────────────────────────────────────────────────────────
from providers import ChatOptions  # noqa: E402


def resolve_role(role: str) -> dict:
    """Role settings with the Reviewer -> Planner default applied."""
    S = settings.get()
    r = S.role(role)
    if role == "reviewer" and (r.get("use_planner") or not r.get("model")):
        r = S.role("planner")
    return r


THINKING_RX = re.compile(r"qwen3|qwq|deepseek-r1|magistral|phi4-reasoning|thinking|-r1", re.IGNORECASE)


# cloud models that reason before they answer: the reasoning counts as output, so a short limit leaves no answer
CLOUD_REASONING_RX = re.compile(r"nemotron-3|intellect-4|particle-1|flint|deepseek-(?:v[3-9]|r\d)|gpt-oss|gpt-5|\bo[134]\b|glm-[45]|kimi-k2|qwen3|qwq|"
                                r"magistral|thinking|reason", re.IGNORECASE)


def is_thinking_model(model: str) -> bool:
    return bool(THINKING_RX.search(model or ""))


def role_options(r: dict, provider_kind: str, role: str = "") -> ChatOptions:
    local = provider_kind == "ollama"
    # A local coder that loops can emit thousands of tokens of the same line: cap one reply
    # (a whole source file fits in 4096 tokens) and penalise repetition.
    reasons = not local and bool(CLOUD_REASONING_RX.search(r.get("model") or ""))
    max_tokens = r.get("max_tokens") or (4096 if local and role == "coder" else
                                         (6000 if reasons else 800) if role == "reviewer" else None)
    model = (r.get("model", "") or "").lower()
    lowers = role in ("coder", "reviewer")          # the Reviewer returns a small JSON patch: no long reasoning
    return ChatOptions(
        repeat_penalty=(1.12 if local and role == "coder" else None),
        think=("low" if local and lowers and "gpt-oss" in model
               else False if local and lowers and is_thinking_model(model) else None),
        temperature=(r.get("temperature") if r.get("temperature") is not None
                     else (0.15 if local and role == "coder" else 0.1 if role == "reviewer" else None)),
        max_tokens=max_tokens,
        num_ctx=r.get("num_ctx") if provider_kind == "ollama" else None,
        keep_alive=settings.get().keep_alive if provider_kind == "ollama" else None,
        timeout=float((r.get("call_timeout") or (90 if reasons else 30)) if role == "reviewer"
                      else (r.get("timeout") or 120)),
        json_mode=(role == "reviewer"))


def _backoff_delay(attempt: int, err: ProviderError) -> float:
    base = min(30.0, 2.0 ** attempt)                    # 1, 2, 4, 8, ...
    if err.retry_after:
        base = max(base, min(err.retry_after, 60.0))
    return base + random.uniform(0, 0.5)


def _sleep(seconds: float, stop) -> bool:
    """Interruptible sleep. Returns False if a stop was requested."""
    end = time.time() + seconds
    while time.time() < end:
        if stop and stop():
            return False
        time.sleep(0.2)
    return True


_B64_RUN = re.compile(r"[A-Za-z0-9+/=]{500,}")
_REPEAT = re.compile(r"(.{30,90}?)\1{4,}", re.S)


def runaway(tail: str) -> bool:
    """A generation stuck in a loop or emitting a base64 blob: stop it instead of waiting for the token limit."""
    return bool(_B64_RUN.search(tail) or _REPEAT.search(tail))


def _stream_call(prov, model, prompt, opts, role, call_id, messages=None):
    """The same single model call as before, but read as a stream so the Model Monitor can show
    tokens as they arrive. Returns (ChatResult, ttft_ms, usage_was_estimated)."""
    msgs = [{"role": "user", "content": prompt}]
    if messages:
        msgs = list(messages)
        if role == "coder" and is_thinking_model(model) and msgs and msgs[-1]["role"] == "user":
            msgs[-1] = {"role": "user", "content": msgs[-1]["content"] + "\n/no_think"}   # qwen3: no reasoning, just the code
        if prov.cfg.kind != "ollama":           # providers without a system role: fold it into the first user turn
            sysm = "\n\n".join(m["content"] for m in msgs if m["role"] == "system")
            msgs = [m for m in msgs if m["role"] != "system"]
            if sysm and msgs:
                msgs[0] = {"role": msgs[0]["role"], "content": sysm + "\n\n" + msgs[0]["content"]}
    t0 = time.time()
    first, text, think, usage, got_chunk, reason = None, [], [], None, False, ""
    nchunks = 0
    try:
        for ch in prov.stream(model, msgs, opts):
            if ch.text or ch.thinking:
                got_chunk = True
                if first is None:
                    first = time.time()
                text.append(ch.text)
                think.append(ch.thinking)
                bus.chunk(call_id, role, ch.text, ch.thinking)
                nchunks += 1
                if role == "coder" and nchunks % 40 == 0 and runaway("".join(text)[-1600:]):
                    reason = "degenerate"            # looping / base64 blob: cut it off now
                    break
            if ch.done and ch.usage:
                usage = ch.usage
            if ch.done and ch.done_reason:
                reason = ch.done_reason
    except ProviderError as e:
        # a server that rejects streaming outright: ask once without it
        if not got_chunk and e.kind == "bad_request" and "stream" in (e.message or "").lower():
            res = prov.chat(model, msgs, opts)
            bus.chunk(call_id, role, res.text, res.thinking)
            return res, int(res.latency_ms), False
        raise
    body, reasoning = "".join(text), "".join(think)
    estimated = not (usage and (usage.prompt_tokens or usage.completion_tokens))
    if estimated:
        usage = Usage(estimate_tokens(prompt), estimate_tokens(body + reasoning))
    total = int((time.time() - t0) * 1000)
    ttft = int((first - t0) * 1000) if first else None
    return ChatResult(text=body, thinking=reasoning, usage=usage, model=model, latency_ms=total,
                      done_reason=reason), ttft, estimated


def _chat_with_retry(pid, model, prompt, r, notify, stop, label, role="", fallback=False, agent="", messages=None,
                     temperature=None, max_tokens=None, think=None):
    """One provider/model with exponential backoff on 429/5xx/timeout/connection. Every attempt
    is reported to the Model Monitor."""
    retries = max(0, int(r.get("retries") or 0))
    prov = get_provider(pid)
    last = None
    for attempt in range(retries + 1):
        cid = bus.start_call(role, pid, model, prompt, attempt + 1, fallback, agent=agent)
        t0 = time.time()
        try:
            opts = role_options(r, prov.cfg.kind, role)
            if temperature is not None:
                opts.temperature = temperature
            if think is not None and prov.cfg.kind != "ollama" and CLOUD_REASONING_RX.search(model or ""):
                opts.think = think
            if max_tokens:
                opts.max_tokens = max_tokens
                if role == "reviewer" and CLOUD_REASONING_RX.search(model or "") and prov.cfg.kind != "ollama":
                    opts.max_tokens = max(max_tokens, 6000)
                if role == "reviewer" and max_tokens > 6000:       # it reads a whole project: give it the time
                    opts.timeout = max(opts.timeout, 240.0)
            res, ttft, est = _stream_call(prov, model, prompt, opts, role, cid, messages)
            bus.end_call(cid, role, True, res.text, res.thinking, res.usage.prompt_tokens,
                         res.usage.completion_tokens, ttft, res.latency_ms, estimated=est,
                         done_reason=res.done_reason)
            return res, attempt + 1
        except ProviderError as e:
            last = e
            bus.end_call(cid, role, False, total_ms=(time.time() - t0) * 1000, error=str(e))
            bus.error(role, e.kind, e.status, e.message, attempt + 1)
            if not e.retryable or attempt >= retries:
                last.attempts = attempt + 1
                raise
            delay = _backoff_delay(attempt, e)
            bus.retry(role, attempt + 2, retries + 1, e.kind, e.status, e.message, delay)
            if notify:
                notify(f"{label}: {e.kind} - retrying in {delay:.0f}s "
                       f"(attempt {attempt + 2}/{retries + 1})")
            if not _sleep(delay, stop):
                last.attempts = attempt + 1
                raise
    raise last  # pragma: no cover


COOLDOWN_S = 60.0
_cooldown: Dict[str, float] = {}          # provider id -> time until which it is skipped (after 503 / 429 / outage)


def cooling(pid: str) -> float:
    return max(0.0, _cooldown.get(pid, 0.0) - time.time())


def call_role(role: str, prompt: str, notify=None, stop=None, agent: str = "", messages=None,
              temperature=None, max_tokens=None, think=None) -> dict:
    """Run one prompt on a role's provider/model, with retries and fallback.

    Returns the legacy dict shape the agent loop expects:
    {"response", "thinking", "eval_count", "prompt_eval_count", "provider", "model"}
    or {"error": "...", "error_card": {...}} on final failure.
    Blocking: call from a worker thread. `notify(str)` receives progress lines
    (retries, fallback); `stop()` aborts backoff waits.
    """
    r = resolve_role(role)
    targets = [(r["provider"], r["model"], "primary")]
    if r.get("fallback_provider") and r.get("fallback_model"):
        targets.append((r["fallback_provider"], r["fallback_model"], "fallback"))
    stand_in = free_models.current(r["provider"], r["model"])
    if stand_in:                             # the chosen free model was gone minutes ago: do not wait for its 404 again
        targets.insert(0, (r["provider"], stand_in, "stand-in"))
    errors = []
    gone = None                              # (pid, model) of the free model being replaced
    i = -1
    while i + 1 < len(targets):              # the list can grow: free models are added after a 404
        i += 1
        pid, model, kind = targets[i]
        label = f"{role} on {pid}/{model}"
        try:
            if not model:
                raise ProviderError("bad_request", f"No model selected for the {role} role")
            if cooling(pid):                 # a provider outage is a provider problem: skip it, never block the run
                raise ProviderError("server", f"{pid} is cooling down after an outage ({cooling(pid):.0f}s left)")
            rr = r if kind in ("primary", "fallback") else {**r, "retries": min(1, int(r.get("retries") or 0))}
            res, attempts = _chat_with_retry(pid, model, prompt, rr, notify, stop, label,
                                             role=role, fallback=(kind != "primary"), agent=agent,
                                             messages=messages, temperature=temperature, max_tokens=max_tokens, think=think)
        except ProviderError as e:
            errors.append((pid, model, e, kind))
            if kind == "stand-in":
                free_models.forget(r["provider"], r["model"])
            # one busy free model says nothing about the others, so a stand-in never puts the provider on hold
            if e.kind in ("server", "rate_limit") and kind in ("primary", "fallback") and not cooling(pid):
                _cooldown[pid] = time.time() + COOLDOWN_S
            nxt = targets[i + 1] if i + 1 < len(targets) else None
            if kind == "primary" and nxt:
                bus.fallback(role, f"{pid}/{model}", f"{nxt[0]}/{nxt[1]}")
                if notify:
                    code = f", HTTP {e.status}" if e.status else ""
                    notify(f"{label} failed ({e.kind}{code}) - switching to fallback {nxt[0]}/{nxt[1]}")
            if stop and stop():
                break
            if e.kind == "model_unavailable" and kind in ("primary", "fallback") and gone is None:
                need = estimate_tokens(prompt) + 4096        # room for the prompt and an answer
                tried = {(p, m) for p, m, *_ in errors}
                subs = [(pid, m, "free") for m in free_models.substitutes(pid, model, role, need)
                        if (pid, m) not in tried]
                if subs:
                    gone = (pid, model)
                    targets += subs
            if notify and gone and i + 1 < len(targets) and targets[i + 1][2] == "free":
                notify(f"{label} is unavailable ({e.kind}) - trying the free model {targets[i + 1][1]}")
            continue
        out = {"response": res.text, "thinking": res.thinking,
               "eval_count": res.usage.completion_tokens,
               "prompt_eval_count": res.usage.prompt_tokens,
               "provider": pid, "model": model, "latency_ms": res.latency_ms,
               "done_reason": res.done_reason}
        if kind == "free":
            out["used_fallback"] = True
            free_models.remember(gone[0], gone[1], model)
            bus.fallback(role, f"{gone[0]}/{gone[1]}", f"{pid}/{model}", free=True)
            if notify:
                notify(f"{role}: {gone[1]} is down, so {model} (also free) answered. It is used for about "
                       f"{free_models.SWAP_TTL // 60} minutes, then your model is tried again.")
        elif kind == "fallback":
            out["used_fallback"] = True
            if notify:
                notify(f"{role}: answered by fallback {pid}/{model}")
        return out
    # the card is about a model the user chose, not about the last stand-in that was tried
    pid, model, e, _ = ([x for x in errors if x[3] in ("primary", "fallback")] or errors)[-1]
    card = {"role": role, "provider": pid, "model": model, "kind": e.kind,
            "status": e.status, "message": redact.redact(e.message),
            "attempts": getattr(e, "attempts", 1),
            "tried": [f"{p}/{m}" for p, m, *_ in errors],
            "hint": _hint(e)}
    return {"error": redact.redact(str(e)), "kind": e.kind, "error_card": card}


def _hint(e: ProviderError) -> str:
    if e.status == 402:
        return ("402 = usage limit or billing required; pick another provider in "
                "Settings or enable a fallback.")
    return {"payment": "Usage limit or billing required: pick another provider in Settings "
                       "or enable a fallback.",
            "auth": "Check the API key in Settings (gear icon) and test the connection.",
            "rate_limit": "Rate limited - wait a bit, lower the request rate, or set a fallback provider.",
            "server": "The provider is having problems - retry later or set a fallback provider.",
            "timeout": "Increase the role's timeout in Advanced, or use a smaller/faster model.",
            "connection": "Is the server running and the base URL correct? Test it in Settings.",
            "model_unavailable": "This provider does not serve that model for your account (a listed "
                                 "model is not always callable). Pick a different model for the role, "
                                 "or set a fallback.",
            "bad_request": "Check the model name for this provider (Fetch models in Settings)."
            }.get(e.kind, "See the message above.")


# ── Preflight ─────────────────────────────────────────────────────────────
import re as _re  # noqa: E402


def _check_target(pid: str, model: str) -> tuple:
    """(ok, reason). Local providers: reachable and (for Ollama) model installed.
    Cloud providers: a real 1-token call, which also catches 402/401/bad model."""
    cfg = configs().get(pid)
    if cfg is None:
        return False, f"unknown provider '{pid}'"
    if not cfg.enabled:
        return False, f"{cfg.name} is disabled in Settings"
    if not model:
        return False, "no model selected"
    if cfg.needs_key and not secrets_store.has_key(pid):
        return False, f"no API key saved for {cfg.name}"
    prov = get_provider(pid)
    try:
        if cfg.local:
            models = prov.list_models(timeout=6)
            if cfg.kind == "ollama" and models:
                names = set(models) | {m.removesuffix(":latest") for m in models}
                if model not in names and model.removesuffix(":latest") not in names:
                    return False, f"model '{model}' is not installed in Ollama (ollama pull {model})"
        else:
            u = prov.chat(model, [{"role": "user", "content": "hi"}],
                          ChatOptions(max_tokens=1, timeout=20)).usage
            provider_usage.record(pid, True, u.prompt_tokens, u.completion_tokens)
    except ProviderError as e:
        if not cfg.local:
            provider_usage.record(pid, False)
        # Some models reject max_tokens=1 style limits; that is not a dead provider.
        if e.kind == "bad_request" and _re.search(r"max_(completion_)?tokens", e.message or ""):
            return True, ""
        code = f"HTTP {e.status} " if e.status else ""
        with _lock:
            status[pid] = ("fail", 0, redact.redact(e.message))
        return False, redact.redact(f"{code}{e.kind}: {e.message} - {_hint(e)}")
    with _lock:
        status[pid] = ("ok", status.get(pid, ("", 0, ""))[1], "preflight ok")
    return True, ""


def preflight(role: str) -> dict:
    """Quick go/no-go for one role. Blocking: call from a worker thread.
    A role with a working fallback passes with `used_fallback` set."""
    r = resolve_role(role)
    pid, model = r["provider"], r["model"]
    ok, reason = _check_target(pid, model)
    out = {"role": role, "provider": pid, "model": model, "ok": ok, "reason": reason,
           "used_fallback": False}
    if not ok and r.get("fallback_provider") and r.get("fallback_model"):
        fok, freason = _check_target(r["fallback_provider"], r["fallback_model"])
        if fok:
            out.update(ok=True, used_fallback=True,
                       reason=f"primary failed ({reason}); fallback "
                              f"{r['fallback_provider']}/{r['fallback_model']} is ready")
        else:
            out["reason"] = f"{reason}; fallback also failed ({freason})"
    return out
