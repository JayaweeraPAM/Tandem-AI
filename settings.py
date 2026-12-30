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
from config import NUM_CTX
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


DEFAULT_MODELS = {"planner": ("openrouter", "nvidia/nemotron-3.5-lightning:free"),
                  "coder": ("freepi", "deepseek-v4.1-flash"),
                  "reviewer": ("openrouter", "nvidia/nemotron-3.5-super-vl:free")}

DEFAULT_SAFETY = {"max_steps": 60, "max_planner_calls": 25, "max_runtime_min": 45,
                  "max_consecutive_failures": 4}


DEFAULT_ORCHESTRATION = {
    "max_depth": 2,
    "max_agents": 8,
    "engine": "solo",            # solo = Planner + Coder plan loop; team = multi-agent orchestration
    "local_concurrency": 1,      # model calls at once across ALL local providers (8 GB VRAM: keep 1)
    "cloud_concurrency": 3,      # model calls at once per cloud provider
    "token_budget": 400000,      # whole-run token budget (pause and ask when reached)
    "require_browser": True,     # a UI validator that cannot start a browser counts as failed
}


# Local Coding Engine (coding_engine/): which backend runs a coding task, and the upstream Tandem's fixed
# proxy (proxy/, http://127.0.0.1:8082/v1) forwards Claude Code's requests to. The proxy address itself is an
# application constant and is deliberately NOT a setting. No secrets here: an upstream key is the provider's
# key in Credential Manager (secrets_store), the same one Settings > Providers saves.
DEFAULT_CODING_ENGINE = {
    "backend": "builtin",            # builtin = Tandem's own agent (read/write tools) | claude_code = Claude Code CLI
    "upstream": {"provider": "llamacpp", "host": "127.0.0.1", "port": 9931, "scheme": "http", "path": "/v1",
                 "model": ""},
    "claude": {"timeout_min": 60,          # whole task wall clock
               "idle_timeout_min": 15,     # no output from the CLI (and no approval pending) this long = stuck
               "run_tests": True,          # Tandem runs the project's tests itself after the CLI finishes
               "planner_spec": True,       # the Planner role writes a build spec (wireframe, design, files) first
               "fix_rounds": 2,            # times Tandem sends the issues its checks found back to Claude Code
               "uiux_review": True,        # one extra round: Claude Code fixes what the browser check measured
               "browser_check": True,      # web builds: open the page at 375px and 1440px and measure it
               "review_timeout_min": 15,   # the clock for that one fix round
               "completion_rounds": 3,     # rounds that write deliverables still missing (only while it gets closer)
               "completion_timeout_min": 30,   # the clock for each completion round
               "route_check": True,        # React/Vite builds: open every route in a browser after the coder
               "code_review": True,        # full-stack builds: the Reviewer role reads the finished code once
               "subagents": True,          # full-stack builds on a cloud model: backend / frontend / reviewer agents
               "ui_base": True,            # React/Vite builds: install Tandem's design system (src/styles/tandem-ui.css)
               "stop_proxy_on_exit": True},
}


def default_settings() -> dict:
    return {
        "version": VERSION,
        "providers": {},        # id -> overrides + custom providers + models cache
        "roles": {
            # A new install starts on these; webui/js/agent-presets.js offers the same three as "Default".
            # They need an OpenRouter and a Freepi key (Settings > Providers) before the first build.
            role: _default_role(pid, model, 240, use_planner=False)
            for role, (pid, model) in DEFAULT_MODELS.items()
        },
        "ollama": {"keep_alive": "30m"},
        # Tiers only HINT the Planner at a plan size; they are never limits.
        # `reactbits` is the component budget for that tier: how many React Bits components a
        # plan may use (min..max) and how many of those may be heavy (WebGL).
        "tiers": {
            "simple": {"label": "Simple", "planning_hint": "small, usually 4-10 steps",
                       "reactbits": {"min": 0, "max": 0, "max_heavy": 0}},
            "normal": {"label": "Normal", "planning_hint": "8-20 steps",
                       "reactbits": {"min": 3, "max": 5, "max_heavy": 0}},
            "premium": {"label": "Premium", "planning_hint": "15-40 steps",
                        "reactbits": {"min": 6, "max": 10, "max_heavy": 2}},
            "custom": {"label": "Custom", "planning_hint": "",
                       "reactbits": {"min": 0, "max": 10, "max_heavy": 2}},
        },
        # Multi-agent orchestration (see docs/MULTI_AGENT_DESIGN.md)
        "orchestration": dict(DEFAULT_ORCHESTRATION),
        # Licensed stock photos (keys in Credential Manager as img_<provider>); see images.py for each policy
        "images": {"pexels": {"enabled": True}, "unsplash": {"enabled": True}, "pixabay": {"enabled": True},
                   "flickr": {"enabled": True}, "openverse": {"enabled": True}, "commons": {"enabled": True},
                   "critique_rounds": 2,
                   # Screenshots sent to the Vision model: downscaled and JPEG-encoded first, so an
                   # unchanged-looking full-page PNG does not cost cloud tokens by the tile (visual_cache.py).
                   "vision_max_width": 1024, "vision_jpeg_quality": 72},
        "design": {"use_skill": True, "use_reactbits": True, "use_motion": True, "skill_path": "",
                   # wallpaper + glass (wallpaper.py): the image PATH only; never pixels or keys
                   "wallpaper": {"path": "", "preset": "", "blur": 18, "dim": 0.55, "panel_alpha": 0.62,
                                 "panel_blur": 16, "reduce_effects": False, "rev": 0},
                   "disabled_components": [], "max_heavy": 2},
        # viewports: width x height the browser verification and screenshots use (verifier.py).
        # Heights matter: a desktop screenshot proves nothing about what fits on a phone.
        "ui": {"tier": "normal", "run_mode": "review",
               "viewports": [[375, 812], [390, 844], [768, 1024], [1366, 768], [1920, 1080]]},
        "replan_every_n": 0,          # Planner review after N clean steps; 0 = only on failure / milestones / final
        "safety": dict(DEFAULT_SAFETY),
        # agent shell commands (agent_tools.decide): ask | allow_all | deny_unlisted; allow/deny = extra rules
        "permissions": {"mode": "ask", "allow": [], "deny": []},
        "hooks": {},                  # hooks.py: {event: [{matcher, if, hooks: [{type: command, command, timeout}]}]}
        "trusted_folders": [],        # folders whose own .tandem hooks may run
        "coding_engine": copy.deepcopy(DEFAULT_CODING_ENGINE),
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
        for key in ("ui", "safety", "design", "orchestration", "images", "permissions", "hooks"):
            if isinstance(incoming.get(key), dict):
                d[key].update(incoming[key])
        ce = incoming.get("coding_engine")
        if isinstance(ce, dict):
            cur = d.setdefault("coding_engine", copy.deepcopy(DEFAULT_CODING_ENGINE))
            if ce.get("backend") in ("builtin", "claude_code"):
                cur["backend"] = ce["backend"]
            for sub in ("upstream", "claude"):
                if isinstance(ce.get(sub), dict):
                    cur[sub].update({k: v for k, v in ce[sub].items() if k in DEFAULT_CODING_ENGINE[sub]})
        if isinstance(incoming.get("trusted_folders"), list):
            d["trusted_folders"] = [str(x) for x in incoming["trusted_folders"]]
        for name, t in (incoming.get("tiers") or {}).items():
            if isinstance(t, dict) and name in d["tiers"]:
                rb = t.pop("reactbits", None)
                d["tiers"][name].update(t)
                if isinstance(rb, dict):
                    d["tiers"][name]["reactbits"].update(rb)
        if isinstance(incoming.get("replan_every_n"), int):
            d["replan_every_n"] = max(0, incoming["replan_every_n"])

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

    # -- tiers / run mode / safety ------------------------------------------
    @property
    def tier(self) -> str:
        t = self.data["ui"].get("tier", "normal")
        return t if t in self.data["tiers"] else "normal"

    def planning_hint(self, tier: str = "") -> str:
        """Hint text for the Planner ('' for custom). Never a limit."""
        return (self.data["tiers"].get(tier or self.tier, {}).get("planning_hint") or "").strip()

    def tier_labels(self) -> Dict[str, str]:
        return {k: v.get("label", k.title()) for k, v in self.data["tiers"].items()}

    # -- design: skill + React Bits ---------------------------------------------
    @property
    def design(self) -> dict:
        return self.data["design"]

    def wallpaper(self) -> dict:
        import wallpaper
        return wallpaper.normalize(self.design.get("wallpaper"))

    def set_wallpaper(self, **fields) -> dict:
        import wallpaper
        with self._lock:
            cur = wallpaper.normalize(self.design.get("wallpaper"))
            cur.update(fields)
            self.data["design"]["wallpaper"] = wallpaper.normalize(cur)
            self.save()
            return dict(self.data["design"]["wallpaper"])

    def set_design(self, **fields) -> None:
        with self._lock:
            self.data["design"].update(fields)
            self.save()

    def reactbits_enabled(self) -> bool:
        return bool(self.design.get("use_reactbits", True))

    def disabled_components(self) -> set:
        return set(self.design.get("disabled_components") or [])

    def reactbits_budget(self, tier: str = "") -> dict:
        """{"min", "max", "max_heavy"} for the tier, with the global heavy cap applied.
        All zeros when React Bits is off."""
        if not self.reactbits_enabled():
            return {"min": 0, "max": 0, "max_heavy": 0}
        b = dict(self.data["tiers"].get(tier or self.tier, {}).get(
            "reactbits", {"min": 0, "max": 0, "max_heavy": 0}))
        cap = int(self.design.get("max_heavy", 2))
        b["max_heavy"] = max(0, min(int(b.get("max_heavy", 0)), cap))
        b["min"] = min(int(b.get("min", 0)), int(b.get("max", 0)))
        return b

    def orchestration(self) -> dict:
        with self._lock:
            out = dict(DEFAULT_ORCHESTRATION)
            out.update(self.data.get("orchestration") or {})
            return out

    def set_orchestration(self, **fields) -> None:
        with self._lock:
            self.data.setdefault("orchestration", dict(DEFAULT_ORCHESTRATION)).update(fields)
            self.save()

    # -- local coding engine --------------------------------------------------------
    def coding_engine(self) -> dict:
        with self._lock:
            out = copy.deepcopy(DEFAULT_CODING_ENGINE)
            cur = self.data.get("coding_engine") or {}
            if cur.get("backend") in ("builtin", "claude_code"):
                out["backend"] = cur["backend"]
            for sub in ("upstream", "claude"):
                out[sub].update({k: v for k, v in (cur.get(sub) or {}).items() if k in out[sub]})
            return out

    def set_coding_engine(self, backend: str = None, upstream: dict = None, claude: dict = None) -> dict:
        """Validated by the caller (coding_engine.config.validate_upstream); unknown keys are ignored here."""
        with self._lock:
            cur = self.data.setdefault("coding_engine", copy.deepcopy(DEFAULT_CODING_ENGINE))
            if backend in ("builtin", "claude_code"):
                cur["backend"] = backend
            for sub, val in (("upstream", upstream), ("claude", claude)):
                if isinstance(val, dict):
                    cur.setdefault(sub, dict(DEFAULT_CODING_ENGINE[sub])).update(
                        {k: v for k, v in val.items() if k in DEFAULT_CODING_ENGINE[sub]})
            self.save()
        return self.coding_engine()

    def set_ui(self, **fields) -> None:
        with self._lock:
            self.data["ui"].update(fields)
            self.save()

    @property
    def run_mode(self) -> str:
        return "auto" if self.data["ui"].get("run_mode") == "auto" else "review"

    @property
    def replan_every_n(self) -> int:
        v = self.data.get("replan_every_n")
        return max(0, int(v if v is not None else 0))

    def safety(self) -> dict:
        with self._lock:
            out = dict(DEFAULT_SAFETY)
            out.update({k: v for k, v in self.data["safety"].items()
                        if k in out and isinstance(v, (int, float)) and v > 0})
            return out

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
