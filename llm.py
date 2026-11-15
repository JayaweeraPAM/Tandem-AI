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
