"""settings.json in %APPDATA%\\TandemAI. Holds everything except secrets
(API keys are in Windows Credential Manager, see secrets_store.py)."""
import copy
import json
import logging
import os
import re
import threading
import time
from dataclasses import asdict
from pathlib import Path
from typing import Dict, List

import paths
from config import BRAINSTORMING_MODEL_NAME, CODING_MODEL_NAME, NUM_CTX
from providers import PRESETS, ProviderConfig

log = logging.getLogger("tandem.settings")
SETTINGS_FILE = paths.SETTINGS_DIR / "settings.json"
VERSION = 1

ROLES = ("planner", "coder", "reviewer")
ROLE_LABELS = {"planner": "Planner / Reasoning", "coder": "Coder", "reviewer": "Reviewer"}
_SENSITIVE_HDR = re.compile(r"(?i)auth|key|token|secret|cookie")
_SECRET_FIELDS = re.compile(r"(?i)api[_-]?key|secret|token|password")


def _default_role(provider, model, timeout, **kw):
    r = {"provider": provider, "model": model, "fallback_provider": "", "fallback_model": "",
         "temperature": None, "max_tokens": None, "num_ctx": NUM_CTX,
         "timeout": timeout, "retries": 3}
    r.update(kw)
    return r


def default_settings() -> dict:
    return {
        "version": VERSION,
        "providers": {},        # id -> overrides + custom providers + models cache
        "roles": {
            # Migrated defaults: the previously hard-coded selections, both on Ollama.
            "planner": _default_role("ollama", BRAINSTORMING_MODEL_NAME, 240),
            "coder": _default_role("ollama", CODING_MODEL_NAME, 240),
            "reviewer": _default_role("ollama", "", 240, use_planner=True),
        },
        "ollama": {"keep_alive": "30m"},
    }


class Settings:
    def __init__(self):
        self._lock = threading.RLock()
        self.data = default_settings()
        self.load()

    # -- persistence ------------------------------------------------------
    def load(self) -> None:
        with self._lock:
            try:
                if SETTINGS_FILE.exists():
                    self._merge(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
            except Exception as e:
                log.warning("Could not read settings.json (%s); using defaults", e)
            else:
                if not SETTINGS_FILE.exists():
                    self.save()

    def save(self) -> None:
        with self._lock:
            SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = SETTINGS_FILE.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(self._scrub(self.data), indent=2), encoding="utf-8")
            os.replace(tmp, SETTINGS_FILE)

    @staticmethod
    def _scrub(obj):
        """Defence in depth: no secret-looking field is ever persisted."""
        if isinstance(obj, dict):
            return {k: Settings._scrub(v) for k, v in obj.items() if not _SECRET_FIELDS.search(k)
                    or k in ("max_tokens",)}
        if isinstance(obj, list):
            return [Settings._scrub(v) for v in obj]
        return obj

    def _merge(self, incoming: dict) -> None:
        incoming = self._scrub(incoming)
        d = self.data
        for pid, p in (incoming.get("providers") or {}).items():
            if isinstance(p, dict):
                d["providers"][pid] = p
        for role in ROLES:
            r = (incoming.get("roles") or {}).get(role)
            if isinstance(r, dict):
                d["roles"][role].update(r)
        if isinstance(incoming.get("ollama"), dict):
            d["ollama"].update(incoming["ollama"])

    # -- providers --------------------------------------------------------
    def provider_configs(self) -> Dict[str, ProviderConfig]:
        """Presets (with saved overrides applied) followed by custom providers."""
        with self._lock:
            out = {}
            for pid, preset in PRESETS.items():
                cfg = copy.deepcopy(preset)
                self._apply(cfg, self.data["providers"].get(pid, {}))
                out[pid] = cfg
            for pid, p in self.data["providers"].items():
                if pid not in PRESETS and p.get("custom"):
                    cfg = ProviderConfig(id=pid, name=p.get("name", pid), kind="openai",
                                         base_url=p.get("base_url", ""), enabled=True,
                                         builtin=False, needs_key=True)
                    self._apply(cfg, p)
                    out[pid] = cfg
            return out

    @staticmethod
    def _apply(cfg: ProviderConfig, over: dict) -> None:
        if "enabled" in over:
            cfg.enabled = bool(over["enabled"])
        if over.get("base_url"):
            cfg.base_url = over["base_url"]
        if isinstance(over.get("headers"), dict):
            cfg.headers = dict(over["headers"])
        if over.get("name") and not cfg.builtin:
            cfg.name = over["name"]

    def set_provider(self, pid: str, **fields) -> None:
        with self._lock:
            self.data["providers"].setdefault(pid, {}).update(fields)
            self.save()

    def add_custom(self, name: str, base_url: str) -> str:
        with self._lock:
            slug = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or "custom"
            pid, n = f"custom_{slug}", 1
            while pid in self.data["providers"] or pid in PRESETS:
                n += 1
                pid = f"custom_{slug}_{n}"
            self.data["providers"][pid] = {"custom": True, "name": name,
                                           "base_url": base_url, "enabled": True}
            self.save()
            return pid

    def remove_custom(self, pid: str) -> None:
        with self._lock:
            if self.data["providers"].get(pid, {}).get("custom"):
                del self.data["providers"][pid]
                self.save()

    def cache_models(self, pid: str, models: List[str]) -> None:
        self.set_provider(pid, models=list(models), models_at=int(time.time()))

    def cached_models(self, pid: str) -> List[str]:
        with self._lock:
            return list(self.data["providers"].get(pid, {}).get("models") or [])

    def sensitive_header_values(self) -> List[str]:
        with self._lock:
            vals = []
            for p in self.data["providers"].values():
                for k, v in (p.get("headers") or {}).items():
                    if _SENSITIVE_HDR.search(k) and isinstance(v, str) and len(v) >= 6:
                        vals.append(v)
                        tail = v.split()[-1]          # "Bearer abc" -> "abc"
                        if tail != v and len(tail) >= 6:
                            vals.append(tail)
            return vals

    # -- roles / misc -----------------------------------------------------
    def role(self, name: str) -> dict:
        with self._lock:
            return dict(self.data["roles"][name])

    def set_role(self, name: str, **fields) -> None:
        with self._lock:
            self.data["roles"][name].update(fields)
            self.save()

    @property
    def providers(self) -> dict:
        return self.data["providers"]

    @property
    def keep_alive(self) -> str:
        return self.data["ollama"].get("keep_alive", "30m")

    # -- import / export (never includes keys) -----------------------------
    def export_to(self, path) -> None:
        with self._lock:
            out = copy.deepcopy(self._scrub(self.data))
            for p in out["providers"].values():
                if isinstance(p.get("headers"), dict):
                    p["headers"] = {k: v for k, v in p["headers"].items()
                                    if not _SENSITIVE_HDR.search(k)}
            Path(path).write_text(json.dumps(out, indent=2), encoding="utf-8")

    def import_from(self, path) -> None:
        with self._lock:
            self._merge(json.loads(Path(path).read_text(encoding="utf-8")))
            self.save()


_instance = None
_ilock = threading.Lock()


def get() -> Settings:
    global _instance
    with _ilock:
        if _instance is None:
            _instance = Settings()
            if not SETTINGS_FILE.exists():
                _instance.save()
        return _instance
