"""Stand-ins for a free model its provider stopped serving (HTTP 404).

Only a FREE model is ever replaced, only by another free model, and only within the same provider: a prompt never
goes to a provider the user did not choose for that agent, and nothing here can start spending credit. A model counts
as free when its id says so (":free" / "-free") AND the provider lists no price for it.
"""
from __future__ import annotations

import re
import threading
import time
from typing import Dict, List, Tuple

from providers import is_free_id

LIST_TTL = 600            # seconds a fetched model list is reused
SWAP_TTL = 600            # seconds a stand-in is used before the chosen model is tried again
MAX_TRIES = 3

# best first; free lists change often, so these rank families, not exact ids
_RANK = [re.compile(p, re.I) for p in (
    r"glm-[45]|deepseek-(v|r)\d|kimi|qwen3-coder|gpt-oss-120b|nemotron.*(ultra|super)|devstral|intellect",
    r"qwen3|gpt-oss|nemotron|llama-3\.3-70b|gemini|mistral|flint|particle",
    r"gemma")]
_SPECIAL = re.compile(r"guard|safety|embed|rerank|moderation|toolcall|(?<![\d.])[1-8](\.\d+)?b\b", re.I)   # not general, or tiny

_lock = threading.Lock()
_lists: Dict[str, Tuple[float, List[dict]]] = {}
_swaps: Dict[tuple, Tuple[str, float]] = {}


def is_free(m: dict) -> bool:
    return is_free_id(str(m.get("id") or "")) and not m.get("price_in") and not m.get("price_out")


def _models(pid: str, fetch: bool) -> List[dict]:
    with _lock:
        t, got = _lists.get(pid, (0.0, []))
    if time.time() - t < LIST_TTL or not fetch:
        return got
    try:
        import llm
        got = llm.get_provider(pid).list_models_info(timeout=10)
    except Exception:
        return got                                        # an old list is better than none
    with _lock:
        _lists[pid] = (time.time(), got)
    return got


def substitutes(pid: str, model: str, role: str = "", min_context: int = 0, fetch: bool = True) -> List[str]:
    """Up to MAX_TRIES free models of the same provider, best first; [] when `model` is not a free one."""
    if not is_free_id(model or ""):
        return []
    ok = [m for m in _models(pid, fetch)
          if is_free(m) and m["id"] != model and not m["id"].startswith("~")            # "~x-latest" is an alias
          and m.get("text_out") is not False and not (role == "coder" and m.get("tools") is False)
          and not (m.get("context") and m["context"] < min_context)]

    def rank(m):
        mid = m["id"]
        family = next((i for i, rx in enumerate(_RANK) if rx.search(mid)), len(_RANK))
        return (bool(_SPECIAL.search(mid)), family, -(m.get("context") or 0), mid)
    return [m["id"] for m in sorted(ok, key=rank)][:MAX_TRIES]


def remember(pid: str, model: str, stand_in: str) -> None:
    with _lock:
        _swaps[(pid, model)] = (stand_in, time.time() + SWAP_TTL)


def forget(pid: str, model: str) -> None:
    with _lock:
        _swaps.pop((pid, model), None)


def current(pid: str, model: str) -> str:
    """The stand-in that worked for this model in the last few minutes, or ''."""
    with _lock:
        stand_in, until = _swaps.get((pid, model), ("", 0.0))
    return stand_in if until > time.time() else ""
