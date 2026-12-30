"""Fixed proxy constants and the upstream configuration the proxy reads.

The listening address is NOT configurable: Claude Code is always pointed at BASE_URL, the proxy binds
to localhost only and never picks another port when 8082 is taken (start_proxy.py reports the conflict).

The upstream (which provider the proxy forwards to) is written by Tandem to UPSTREAM_FILE as plain JSON
without secrets. API keys stay in the OS keychain (Windows Credential Manager) under the same service
name Tandem's secrets_store uses; the proxy reads them itself, so a key never travels through argv,
environment dumps or log files.

This module deliberately imports nothing from the Tandem agent: the proxy is an independent process.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Optional

# ── fixed internal endpoint (application constants, never user settings) ────────────────────────────
HOST = "127.0.0.1"
PORT = 8082
BASE_URL = f"http://{HOST}:{PORT}/v1"          # the Anthropic-compatible endpoint
ORIGIN = f"http://{HOST}:{PORT}"              # what ANTHROPIC_BASE_URL gets (the CLI appends /v1/messages)
SERVICE_NAME = "tandem-proxy"                 # /health identifies the process as ours (port-conflict check)
VERSION = "1.0.0"

# ── where Tandem leaves the upstream choice ────────────────────────────────────────────────────────
_appdata = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
PROXY_DIR = Path(os.environ.get("TANDEM_PROXY_DIR") or (_appdata / "TandemAI" / "proxy"))
UPSTREAM_FILE = PROXY_DIR / "upstream.json"
PID_FILE = PROXY_DIR / "proxy.pid"
LOG_FILE = PROXY_DIR / "proxy.log"

KEYRING_SERVICE = os.environ.get("TANDEM_KEYRING_SERVICE") or "TandemAI"
CLIENT_TOKEN_ID = "tandem_proxy_client"       # keychain entry: the token Claude Code must present

DEFAULT_UPSTREAM = {
    "provider_id": "llamacpp",       # the Tandem provider id (also the keychain entry of its API key)
    "provider_name": "llama.cpp",
    "adapter": "openai",             # openai | anthropic   (see model_client.ADAPTERS)
    "base_url": "",                  # e.g. http://<host>:9931/v1  (no default host: the user sets it)
    "model": "",
    "free_models": [],               # free stand-ins, tried in order when a free `model` answers 404
    "needs_key": False,
    "timeout": 900,                  # seconds for one upstream request (local models can be slow)
    "max_tokens_cap": 32768,         # hard cap on max_tokens forwarded upstream
    "headers": {},                   # extra NON-secret headers
}


def _keyring_get(entry: str) -> str:
    try:
        import keyring
        return keyring.get_password(KEYRING_SERVICE, entry) or ""
    except Exception:
        return ""


class UpstreamConfig:
    """Re-reads UPSTREAM_FILE when it changes, so a new provider/model applies without a restart."""

    def __init__(self, path: Path = None):
        self.path = Path(path or UPSTREAM_FILE)
        self._lock = threading.Lock()
        self._mtime = None
        self._data = dict(DEFAULT_UPSTREAM)
        self._key_cache = ("", "", 0.0)       # (provider_id, key, fetched_at)

    def get(self) -> dict:
        with self._lock:
            try:
                m = self.path.stat().st_mtime_ns
            except OSError:
                m = None
            if m != self._mtime:
                self._mtime = m
                data = dict(DEFAULT_UPSTREAM)
                if m is not None:
                    try:
                        loaded = json.loads(self.path.read_text(encoding="utf-8"))
                        if isinstance(loaded, dict):
                            data.update({k: v for k, v in loaded.items() if k in DEFAULT_UPSTREAM})
                    except (OSError, ValueError):
                        pass
                self._data = data
                self._key_cache = ("", "", 0.0)
            return dict(self._data)

    def api_key(self, cfg: Optional[dict] = None) -> str:
        """The upstream API key from the keychain ('' when the provider needs none). Cached 15 s."""
        cfg = cfg or self.get()
        if not cfg.get("needs_key"):
            return ""
        env = os.environ.get("TANDEM_PROXY_UPSTREAM_KEY")     # tests only; Tandem never sets it
        if env:
            return env
        pid = cfg.get("provider_id") or ""
        cached_pid, key, at = self._key_cache
        if cached_pid == pid and time.time() - at < 15:
            return key
        key = _keyring_get(pid)
        self._key_cache = (pid, key, time.time())
        return key


def client_token() -> str:
    """The token Claude Code presents (x-api-key / Bearer). Tandem creates it and passes it to the proxy
    process in its environment; the keychain copy lets a restarted Tandem reuse a running proxy."""
    return os.environ.get("TANDEM_PROXY_TOKEN") or _keyring_get(CLIENT_TOKEN_ID)
