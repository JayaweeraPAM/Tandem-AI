"""Glue between settings, secrets and provider adapters.

Everything here blocks on the network: call from worker threads only.
"""
import threading
from typing import Dict, List, Tuple

import redact
import secrets_store
import settings
from providers import LLMProvider, ProviderConfig, ProviderError, make_provider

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


def role_options(r: dict, provider_kind: str) -> ChatOptions:
    return ChatOptions(
        temperature=r.get("temperature"), max_tokens=r.get("max_tokens"),
        num_ctx=r.get("num_ctx") if provider_kind == "ollama" else None,
        keep_alive=settings.get().keep_alive if provider_kind == "ollama" else None,
        timeout=float(r.get("timeout") or 120))


def call_role(role: str, prompt: str) -> dict:
    """Run one prompt on a role's provider/model.

    Returns the legacy dict shape the agent loop expects:
    {"response", "thinking", "eval_count", "prompt_eval_count", "provider", "model"}
    or {"error": "..."} on failure. Blocking: call from a worker thread.
    """
    r = resolve_role(role)
    pid, model = r["provider"], r["model"]
    try:
        if not model:
            raise ProviderError("bad_request", f"No model selected for the {role} role")
        prov = get_provider(pid)
        res = prov.chat(model, [{"role": "user", "content": prompt}],
                        role_options(r, prov.cfg.kind))
    except ProviderError as e:
        return {"error": redact.redact(str(e)), "kind": e.kind}
    return {"response": res.text, "thinking": res.thinking,
            "eval_count": res.usage.completion_tokens,
            "prompt_eval_count": res.usage.prompt_tokens,
            "provider": pid, "model": model, "latency_ms": res.latency_ms}
