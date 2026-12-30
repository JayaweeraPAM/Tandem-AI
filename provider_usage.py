"""What each provider was used for, and what the provider itself says is left.

Two sources, never mixed:
  * counted here: requests, failures and tokens of every model call Tandem makes (monitor.bus and the Claude Code
    proxy events), kept as daily totals in %APPDATA%\\TandemAI\\usage.json. No prompts, no keys.
  * reported by the provider: rate-limit headers of the last reply (providers.rate_limits), and the balance for the
    providers with an API-key balance endpoint (OpenRouter, DeepSeek, OrcaRouter).

Counting is in memory until open_store() is called (the app does, at start), so tests never touch the user's file.
"""
from __future__ import annotations

import datetime
import json
import logging
import os
import threading
from urllib.parse import urlparse

import paths

log = logging.getLogger("tandem.usage")
FILE = paths.SETTINGS_DIR / "usage.json"
KEEP_DAYS = 62                       # enough for "this month"; older days live on in "total" only
FIELDS = ("requests", "errors", "tokens_in", "tokens_out", "estimated")

_lock = threading.RLock()
_data: dict = {}                     # pid -> {"since": day, "total": {...}, "days": {"2026-12-25": {...}}}
_persist = False


def _today() -> datetime.date:
    return datetime.date.today()


def _num(v) -> int:
    return int(v) if isinstance(v, (int, float)) and v > 0 else 0


def _bucket(src=None) -> dict:
    src = src if isinstance(src, dict) else {}
    return {f: _num(src.get(f)) for f in FIELDS}


def open_store() -> None:
    """Load the saved totals and save from now on. Safe to call more than once."""
    global _persist
    with _lock:
        if _persist:
            return
        _persist = True
        try:
            raw = json.loads(FILE.read_text(encoding="utf-8")) if FILE.exists() else {}
            for pid, p in (raw.items() if isinstance(raw, dict) else ()):
                if isinstance(p, dict):
                    days = p.get("days") if isinstance(p.get("days"), dict) else {}
                    _data[pid] = {"since": str(p.get("since") or ""), "total": _bucket(p.get("total")),
                                  "days": {str(d): _bucket(b) for d, b in days.items()}}
        except (OSError, ValueError) as e:
            log.warning("Could not read usage.json (%s); counting from zero", e)


def _save() -> None:
    try:
        FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = FILE.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(_data, indent=1), encoding="utf-8")
        os.replace(tmp, FILE)
    except OSError as e:
        log.warning("Could not save usage.json: %s", e)


def _resolve(provider: str) -> str:
    """Provider id for an id or a display name (the proxy reports names); '' for anything that is no provider,
    such as the "Claude Code CLI" cards."""
    import settings
    cfgs = settings.get().provider_configs()
    if provider in cfgs:
        return provider
    return next((pid for pid, c in cfgs.items() if c.name == provider), "")


def record(provider: str, ok: bool, tokens_in=0, tokens_out=0, estimated=False) -> None:
    """Count one model call. Never raises: accounting must not break a run."""
    try:
        pid = _resolve(provider or "")
        if not pid:
            return
        day = _today()
        with _lock:
            p = _data.setdefault(pid, {"since": day.isoformat(), "total": _bucket(), "days": {}})
            for b in (p["total"], p["days"].setdefault(day.isoformat(), _bucket())):
                b["requests"] += 1
                b["errors"] += 0 if ok else 1
                b["tokens_in"] += _num(tokens_in)
                b["tokens_out"] += _num(tokens_out)
                b["estimated"] += 1 if estimated else 0
            oldest = (day - datetime.timedelta(days=KEEP_DAYS)).isoformat()
            for d in [d for d in p["days"] if d < oldest]:
                del p["days"][d]
            if _persist:
                _save()
    except Exception as e:
        log.warning("usage not counted: %s", e)


def summary(pid: str) -> dict:
    """{today, week, month, total, since}; the week starts on Monday, days are local days."""
    day = _today()
    starts = {"today": day, "week": day - datetime.timedelta(days=day.weekday()), "month": day.replace(day=1)}
    with _lock:
        p = _data.get(pid) or {}
        out = {"total": _bucket(p.get("total")), "since": p.get("since", "")}
        for name, start in starts.items():
            b = _bucket()
            for d, v in (p.get("days") or {}).items():
                if start.isoformat() <= d <= day.isoformat():
                    for f in FIELDS:
                        b[f] += v[f]
            out[name] = b
    return out


# ── balances reported by the provider ───────────────────────────────────────────────────────────────────────
def _deepseek(d: dict) -> list:
    return [{"label": "Balance", "amount": float(b["total_balance"]), "currency": str(b.get("currency") or "USD")}
            for b in d.get("balance_infos") or []]


def _orcarouter(d: dict) -> list:
    d = d.get("data") or {}
    rows = [("Wallet", "wallet_usd"), ("This key can spend", "spendable_usd"),
            ("Agent cap left this month", "agent_month_left_usd")]
    return [{"label": label, "amount": float(d[k]), "currency": "USD"} for label, k in rows if d.get(k) is not None]


BALANCE = {"deepseek": ("https://api.deepseek.com/user/balance", _deepseek),
           "orcarouter": ("https://api.orcarouter.ai/v1/tools/balance", _orcarouter)}


def has_account(pid: str) -> bool:
    return pid == "openrouter" or pid in BALANCE


def account(cfg, key: str, timeout: float = 8) -> dict:
    """{ok, balances} or OpenRouter's account info, or {ok: False, error}. Blocking. The key is never returned."""
    if not has_account(cfg.id):
        return {"ok": False, "error": ""}
    if not key:
        return {"ok": False, "error": "No API key saved"}
    if cfg.id == "openrouter":
        from auth import openrouter_oauth
        return openrouter_oauth.get_account_info(timeout, key=key)
    url, parse = BALANCE[cfg.id]
    # a base URL pointed at another server means the key may belong to that server: do not send it elsewhere
    if urlparse(cfg.base_url).hostname != urlparse(url).hostname:
        return {"ok": False, "error": "Balance is not available with a custom base URL"}
    try:
        import requests
        r = requests.get(url, headers={"Authorization": f"Bearer {key}"}, timeout=timeout, allow_redirects=False)
        if r.status_code in (401, 403):
            return {"ok": False, "error": f"{cfg.name} rejected the saved key"}
        if r.status_code != 200:
            return {"ok": False, "error": f"{cfg.name} did not report a balance (HTTP {r.status_code})"}
        return {"ok": True, "balances": parse(r.json())}
    except requests.exceptions.RequestException as e:
        return {"ok": False, "error": f"Could not reach {cfg.name} ({type(e).__name__})"}
    except (ValueError, KeyError, TypeError, AttributeError):
        return {"ok": False, "error": f"{cfg.name} sent a balance Tandem could not read"}
