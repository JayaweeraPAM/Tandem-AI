"""Upstream settings for the Local Coding Engine: validation, and the translation from Tandem's provider
settings into the file the proxy reads (proxy/config.UPSTREAM_FILE).

The proxy address is a constant (proxy.config.BASE_URL); only the UPSTREAM is configurable: provider,
host, port, model. Credentials are the provider's key in Credential Manager (secrets_store) - nothing here
ever holds or writes a key.
"""
from __future__ import annotations

import ipaddress
import json
import os
import re
from typing import Tuple
from urllib.parse import urlparse

import free_models
from proxy import config as proxy_config

_HOST_RX = re.compile(r"^(?=.{1,253}$)(?!-)[A-Za-z0-9-]{1,63}(?<!-)(\.(?!-)[A-Za-z0-9-]{1,63}(?<!-))*$")
_MODEL_RX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,199}$")
MIN_CONTEXT = 64_000        # Claude Code's own instructions and tools need about this much room
_LOOPBACK = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


def provider_cfg(pid: str):
    import settings as _settings
    return _settings.get().provider_configs().get(pid)


def preset_parts(pid: str) -> dict:
    """Host/port/scheme/path of a provider's configured base URL (to prefill the upstream fields)."""
    cfg = provider_cfg(pid)
    if cfg is None:
        return {}
    u = urlparse(cfg.base_url)
    path = u.path.rstrip("/")
    if cfg.kind == "ollama" and not path.endswith("/v1"):
        path = (path + "/v1") if path else "/v1"          # Ollama's OpenAI-compatible API
    return {"scheme": u.scheme or "http", "host": u.hostname or "", "port": u.port or (443 if u.scheme == "https" else 80),
            "path": path or "", "kind": cfg.kind, "needs_key": bool(cfg.needs_key), "local": bool(cfg.local),
            "name": cfg.name}


def validate_host(host: str) -> str:
    host = (host or "").strip()
    if not host:
        return "the upstream host is empty"
    try:
        ipaddress.ip_address(host.strip("[]"))
        return ""
    except ValueError:
        pass
    return "" if _HOST_RX.match(host) else f"'{host}' is not a valid IP address or host name"


def validate_upstream(up: dict) -> Tuple[dict, str]:
    """(normalised upstream, '' or the reason it is invalid)."""
    out = dict(up or {})
    pid = str(out.get("provider") or "").strip()
    if not pid or provider_cfg(pid) is None:
        return out, f"unknown provider '{pid}'"
    out["provider"] = pid
    out["host"] = str(out.get("host") or "").strip()
    err = validate_host(out["host"])
    if err:
        return out, err
    try:
        port = int(out.get("port"))
    except (TypeError, ValueError):
        return out, "the upstream port must be a number"
    if not 1 <= port <= 65535:
        return out, "the upstream port must be between 1 and 65535"
    out["port"] = port
    if port == proxy_config.PORT and out["host"].lower().strip("[]") in _LOOPBACK:
        return out, (f"{out['host']}:{port} is Tandem's own proxy; the upstream must be the model server "
                     f"(llama.cpp listens on 9931 by default)")
    scheme = str(out.get("scheme") or "http").lower()
    if scheme not in ("http", "https"):
        return out, "the scheme must be http or https"
    out["scheme"] = scheme
    path = str(out.get("path") if out.get("path") is not None else "/v1").strip()
    if path and not path.startswith("/"):
        path = "/" + path
    if re.search(r"[\s?#]", path):
        return out, "the API path may not contain spaces, ? or #"
    out["path"] = path.rstrip("/")
    model = str(out.get("model") or "").strip()
    if model and not _MODEL_RX.match(model):
        return out, f"'{model}' is not a valid model identifier"
    out["model"] = model
    return out, ""


def base_url(up: dict) -> str:
    host = up["host"]
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"                                  # IPv6 literal
    default = 443 if up["scheme"] == "https" else 80
    port = "" if int(up["port"]) == default else f":{up['port']}"
    return f"{up['scheme']}://{host}{port}{up.get('path') or ''}"


def proxy_upstream(up: dict) -> dict:
    """The JSON the proxy reads (no secrets: needs_key only says whether to look one up)."""
    cfg = provider_cfg(up["provider"])
    adapter = "anthropic" if cfg is not None and cfg.kind == "anthropic" else "openai"
    return {"provider_id": up["provider"], "provider_name": cfg.name if cfg else up["provider"],
            "adapter": adapter, "base_url": base_url(up), "model": up.get("model") or "",
            # already-fetched list only (no network here): the engine's preflight fetches it
            "free_models": free_models.substitutes(up["provider"], up.get("model") or "", "coder", MIN_CONTEXT, fetch=False),
            # a local server started with --api-key has a key saved although its preset needs none
            "needs_key": bool(cfg and (cfg.needs_key or _has_key(up["provider"]))),
            "headers": {k: v for k, v in (cfg.headers or {}).items()
                        if not re.search(r"(?i)auth|key|token|secret|cookie", k)} if cfg else {},
            # a cloud model may write 64k tokens in one reply; the proxy lowers it when the provider refuses
            "timeout": 900, "max_tokens_cap": 32768 if cfg is None or cfg.local else 65536}


def _has_key(pid: str) -> bool:
    try:
        import secrets_store
        return secrets_store.has_key(pid)
    except Exception:
        return False


def write_proxy_upstream(up: dict) -> dict:
    data = proxy_upstream(up)
    proxy_config.PROXY_DIR.mkdir(parents=True, exist_ok=True)
    tmp = proxy_config.UPSTREAM_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, proxy_config.UPSTREAM_FILE)
    return data


def credential_status(pid: str) -> str:
    """'not needed' | 'saved' | 'missing' (never the key itself)."""
    cfg = provider_cfg(pid)
    if cfg is None:
        return "not needed"
    if _has_key(pid):
        return "saved"
    return "missing" if cfg.needs_key else "not needed"
