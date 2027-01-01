"""Bridge between the Python engine and the web UI (webui/).

WebDelegate is the engine's `ui` object (the same methods agent_core calls on the Tk window). Every call becomes a
JSON event in a thread-safe queue; the page polls Api.events() every ~100 ms, so engine threads never touch the
window. Questions that block the engine (ask_user) wait on a threading.Event that Api.answer() resolves.
Api is exposed to JavaScript as window.pywebview.api."""
from __future__ import annotations

import datetime
import itertools
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import llm
from providers import is_free_id
import redact
import settings as _settings
from config import WORKSPACE_ROOT

GOAL_TYPES = ["Write code", "Fix bug", "Refactor", "Research", "Web Design", "Full-stack app"]
RUN_MODES = {"review": "Review plan then run", "auto": "Auto-run"}
ENGINES = {"solo": "Solo", "trio": "Trio", "team": "Team"}
RECOMMENDED_CODER = "qwen2.5-coder:7b-instruct-q4_K_M"


def new_build_workspace() -> Path:
    WORKSPACE_ROOT.mkdir(parents=True, exist_ok=True)
    path = WORKSPACE_ROOT / ("build-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    path.mkdir(parents=True, exist_ok=True)
    return path


def plan_to_dict(plan) -> dict:
    if plan is None:
        return {}
    return {"complexity": getattr(plan, "complexity", ""), "reasoning": getattr(plan, "reasoning", ""),
            "generic": bool(getattr(plan, "generic", False)),
            "steps": [{"id": s.id, "title": s.title, "instruction": s.instruction, "files": list(s.files or []),
                       "status": getattr(s, "status", "pending")} for s in plan.steps]}


class EventQueue:
    def __init__(self):
        self._lock = threading.Lock()
        self._items: List[dict] = []
        self._seq = itertools.count(1)

    def push(self, event_type: str, /, **data) -> None:
        """event_type is positional-only: payload fields may be named anything, including 'kind' or 'type'
        (a 'kind' field once collided with this parameter and crashed a run at its first plan change)."""
        item = {"seq": next(self._seq), "t": time.time(), **data}
        item["type"] = event_type
        with self._lock:
            self._items.append(item)

    def drain(self, limit: int = 500) -> List[dict]:
        with self._lock:
            out, self._items = self._items[:limit], self._items[limit:]
        return out


class WebDelegate:
    """The engine's view of the UI. Attribute names mirror the Tk window so agent_core needs no changes."""

    def __init__(self, events: EventQueue, workspace: Optional[str] = None):
        self.ev = events
        self.changes: Dict[str, dict] = {}
        self._changes_lock = threading.Lock()
        self.current_workspace_path = workspace or str(new_build_workspace())
        self._stop_requested = False
        self.session_history: List[str] = []
        self.current_turns: List[str] = []
        self.planner_calls = 0
        self.verify_state: dict = {}
        self.plan_brief: dict = {}
        self.design_system = ""
        self.design_ctx: dict = {}
        self.plan = None
        self.running = False
        self.tokens = 0
        self.run_started = 0.0
        self._questions: Dict[str, dict] = {}
        self._qid = itertools.count(1)
        self._pending_plan: Optional[dict] = None

    # ── log + status ────────────────────────────────────────────────────────────
    def log_terminal(self, msg, tag: str = "info"):
        self.ev.push("log", text=redact.redact(str(msg)), tag=tag,
                     ts=datetime.datetime.now().strftime("%H:%M:%S"))

    def log_ai_status(self, status: str, meta: str = ""):
        self.ev.push("status", status=status, meta=redact.redact(meta or ""))

    def log_ai_step(self, index, total, tool_json, preamble: str = "", attempt: int = 1):
        try:
            data = json.loads(tool_json) if isinstance(tool_json, str) else dict(tool_json or {})
        except ValueError:
            data = {"raw": str(tool_json)[:2000]}
        self.ev.push("step", index=index, total=total, tool=data.get("tool", ""), path=data.get("path", ""),
                     detail=redact.redact(str(data.get("content") or data.get("command") or data.get("message") or "")[:1500]),
                     preamble=redact.redact(preamble or "")[:800], attempt=attempt)

    def log_ai_result(self, ok: bool, result: str):
        self.ev.push("step_result", ok=bool(ok), text=redact.redact(str(result))[:1500])

    def log_tool_call(self, tool: str, detail: str):
        self.ev.push("tool", tool=tool, detail=redact.redact(str(detail))[:800])

    def engine_note(self, text: str):
        """What the Claude Code engine said between its tool calls (Agent view timeline)."""
        self.ev.push("engine_note", text=redact.redact(str(text))[:4000])

    def engine_spec(self, spec: dict):
        """The Planner's build spec for a Claude Code task (Agent view card)."""
        keep = {k: spec.get(k) for k in ("markdown", "path", "plan_steps", "files", "wireframe", "fonts", "palette",
                                         "images", "visual")}
        self.ev.push("engine_spec", **json.loads(redact.redact(json.dumps(keep, default=str))))

    def engine_activity(self, phase: str, detail: str = ""):
        """What the engine is doing right now (the Agent view's live activity card)."""
        self.ev.push("activity", phase=phase, detail=redact.redact(str(detail))[:200])

    def engine_stream(self, turn: int, text: str):
        """The model's words as they arrive (Agent view: one live bubble per turn)."""
        self.ev.push("engine_stream", turn=int(turn), text=redact.redact(str(text)))

    def engine_stream_end(self, turn: int):
        self.ev.push("engine_stream_end", turn=int(turn))

    def engine_code(self, key: str, tool: str, path: str, text: str, state: str):
        """The code Claude Code is writing. state: live (text is the next piece), done (text is all of it) or
        cut (the call never completed, nothing was saved)."""
        self.ev.push("engine_code", key=str(key), tool=str(tool), path=redact.redact(str(path)),
                     text=redact.redact(str(text)), state=state)

    def engine_agent(self, **a):
        """One subagent of Claude Code: its card in the Agent view is updated in place (key: id)."""
        self.ev.push("engine_agent", **json.loads(redact.redact(json.dumps(a, default=str))))

    def engine_result(self, **data):
        """The Claude Code task's verdict as Tandem validated it (Agent view timeline)."""
        self.ev.push("engine_result", **json.loads(redact.redact(json.dumps(data, default=str))))

    def log_plan_change(self, kind: str, text: str):
        self.ev.push("plan_change", kind=kind, text=redact.redact(text))

    def set_status_text(self, line: str):
        self.ev.push("efficiency", text=line)

    def show_llm_error(self, data: dict):
        card = data.get("error_card") or {}
        if isinstance(card, str):
            card = {"message": card}
        self.ev.push("llm_error", error=redact.redact(str(data.get("error", ""))), card={
            k: redact.redact(str(v)) for k, v in card.items() if k in ("role", "provider", "model", "kind", "status",
                                                                         "message", "hint")})

    def _increment_tokens(self, n):
        self.tokens += int(n or 0)
        self.ev.push("tokens", total=self.tokens)

    def refresh_file_tree(self, *_a):
        self.ev.push("files_changed")

    def _show_diff(self, filepath: str):
        self.ev.push("diff", path=str(filepath))

    def record_change(self, path: str, before, after: str):
        """The agent wrote `path`: keep the first `before` (for reject) and the latest `after`."""
        key = os.path.normcase(os.path.abspath(path))
        with self._changes_lock:
            ch = self.changes.get(key)
            if ch is None:
                ch = self.changes[key] = {"path": os.path.abspath(path), "before": before, "status": "pending"}
            ch["after"], ch["status"], ch["t"] = after, "pending", time.time()
        self.ev.push("change", path=os.path.abspath(path))

    def set_running(self, running: bool):
        self.running = bool(running)
        if running and not self.run_started:
            self.run_started = time.time()
        if not running:
            self.run_started = 0.0
        self.ev.push("running", running=self.running)

    def update_checklist(self, plan):
        self.plan = plan
        self.ev.push("plan", plan=plan_to_dict(plan), review=False)

    # ── models ──────────────────────────────────────────────────────────────────
    def get_brainstorming_model(self) -> str:
        return llm.resolve_role("planner").get("model", "")

    def get_coding_model(self) -> str:
        return llm.resolve_role("coder").get("model", "")

    # ── blocking questions ──────────────────────────────────────────────────────
    def ask_user(self, title: str, message: str, buttons, timeout: Optional[float] = None) -> str:
        """Blocks the engine until the page answers. Stop, or `timeout` seconds without an answer, answers with the
        safe (last) option, so an unattended run never hangs on a question."""
        buttons = list(buttons)
        qid = str(next(self._qid))
        box = {"event": threading.Event(), "choice": None}
        self._questions[qid] = box
        self.ev.push("ask", id=qid, title=title, message=redact.redact(message), buttons=buttons,
                     timeout=int(timeout) if timeout else 0)
        deadline = time.time() + timeout if timeout else None
        while not box["event"].wait(0.25):
            if self._stop_requested and buttons:
                box["choice"] = buttons[-1]
                break
            if deadline and time.time() >= deadline:
                box["choice"] = buttons[-1]
                self.ev.push("ask_expired", id=qid, choice=buttons[-1])
                self.log_terminal(f"No answer to '{title}' in {int(timeout // 60)} min: answered "
                                  f"'{buttons[-1]}'", tag="info")
                break
        self._questions.pop(qid, None)
        return box["choice"] or buttons[-1]

    def answer(self, qid: str, choice: str) -> bool:
        box = self._questions.get(str(qid))
        if not box:
            return False
        box["choice"] = choice
        box["event"].set()
        return True

    # ── planning flow ───────────────────────────────────────────────────────────
    def show_plan(self, plan, goal, goal_type, context_hints: str = "", brief: dict = None):
        self.plan = plan
        if self._stop_requested:
            self.log_ai_status("Stopped", "stopped while planning")
            self.set_running(False)
            return
        auto = _settings.get().run_mode == "auto" and not getattr(plan, "generic", False)
        self._pending_plan = {"plan": plan, "goal": goal, "goal_type": goal_type, "hints": context_hints}
        self.ev.push("plan", plan=plan_to_dict(plan), review=not auto,
                     brief={k: redact.redact(str(v)) for k, v in (brief or {}).items()})
        if auto:
            self.approve_plan()

    def show_planner_failure(self, data, reason, goal, goal_type, context_hints):
        self._pending_retry = {"goal": goal, "goal_type": goal_type, "hints": context_hints}
        card = (data or {}).get("error_card") or {}
        if isinstance(card, str):
            card = {"message": card}
        self.ev.push("planner_failed", reason=redact.redact(str(reason)),
                     card={k: redact.redact(str(v)) for k, v in card.items()})
        self.set_running(False)

    def approve_plan(self) -> bool:
        from agent_core import start_agent_thread
        p = self._pending_plan
        if not p:
            return False
        self._pending_plan = None
        plan = p["plan"]
        if getattr(plan, "edited", False):
            plan.finalize_user_edits()
        self.log_terminal(f"Plan approved: the coding model takes over ({self.get_coding_model()}).")
        self.update_checklist(plan)
        start_agent_thread(self, p["goal"], p["goal_type"], plan, p["hints"])
        return True

    def reject_plan(self) -> bool:
        if not self._pending_plan:
            return False
        self._pending_plan = None
        self.log_ai_status("Stopped", "plan rejected")
        self.set_running(False)
        return True


class Api:
    """window.pywebview.api.* : every method returns JSON-serialisable data."""

    def __init__(self, workspace: Optional[str] = None):
        self.events_q = EventQueue()
        self.ui = WebDelegate(self.events_q, workspace)
        self._window = None
        try:                                   # session log (logs/session-*.jsonl), as the Tk window does
            from monitor import bus
            bus.open_session()
            import provider_usage
            provider_usage.open_store()
        except Exception:
            pass
        self._orphans = []
        try:                                   # Claude Code processes a crashed Tandem left behind: stop them
            from coding_engine.process import recover_orphans
            self._orphans = recover_orphans()
            for o in self._orphans:
                if o.get("was_running"):
                    self.ui.log_terminal(f"Stopped a Claude Code process left from a previous Tandem session "
                                         f"(session {str(o.get('session_id'))[:8]} in {o.get('workspace')}). "
                                         f"It was not restarted.", tag="info")
        except Exception:
            pass

    def bind_window(self, window):
        self._window = window

    # ── state ────────────────────────────────────────────────────────────────────
    def init(self) -> dict:
        S = _settings.get()
        orch = S.orchestration() if hasattr(S, "orchestration") else {}
        return {"workspace": self.ui.current_workspace_path,
                "workspace_name": os.path.basename(self.ui.current_workspace_path),
                "agents": self.agents(), "goal_types": GOAL_TYPES,
                "tiers": S.tier_labels(), "tier": S.tier, "run_modes": RUN_MODES, "run_mode": S.run_mode,
                "engines": ENGINES, "engine": orch.get("engine", "solo"),
                "coding_backend": S.coding_engine().get("backend", "builtin"),
                "wallpaper": S.wallpaper(), "running": self.ui.running,
                "reduce_motion": bool(S.data.get("ui", {}).get("reduce_motion")),
                "account": self._account_brief()}

    # ── OpenRouter account (title bar) ───────────────────────────────────────────────
    @staticmethod
    def _account_brief() -> dict:
        """Cheap: a keyring read, no network. The key itself never reaches the page."""
        from auth import openrouter_oauth as oro
        key = oro.get_api_key()
        return {"signed_in": bool(key), "masked": oro.mask(key)}

    def account_status(self) -> dict:
        """Returns the cheap state now; the credit details follow as an 'account' event."""
        brief = self._account_brief()
        if brief["signed_in"]:
            def run():
                from auth import openrouter_oauth as oro
                self.events_q.push("account", **oro.get_account_info())
            threading.Thread(target=run, daemon=True).start()
        return brief

    def openrouter_sign_in(self) -> dict:
        """Starts the browser sign-in (PKCE) in the background; progress arrives as 'account' events."""
        from auth import openrouter_oauth as oro
        flow = getattr(self, "_signin", None)
        if flow is not None and not flow.done:
            return {"ok": True, "state": flow.state}

        def on_state(state: str, info: dict):
            self.events_q.push("account", signed_in=state == "signed_in", state=state,
                               error=redact.redact(info.get("error", "")))
            if state == "signed_in":
                try:
                    _settings.get().set_provider("openrouter", enabled=True)
                except Exception:
                    pass
                llm.status.pop("openrouter", None)
                self.probe_agents()
                self.account_status()
        try:
            self._signin = oro.SignIn(on_state).start()
        except Exception as e:
            return {"ok": False, "error": redact.redact(f"Could not start sign-in: {e}")}
        return {"ok": True, "state": "waiting"}

    def openrouter_cancel_sign_in(self) -> dict:
        flow = getattr(self, "_signin", None)
        if flow is not None and not flow.done:
            flow.cancel()
        return {"ok": True}

    def openrouter_sign_out(self) -> dict:
        from auth import openrouter_oauth as oro
        oro.logout()
        llm.status.pop("openrouter", None)
        self.events_q.push("account", signed_in=False, state="signed_out")
        self.events_q.push("agents", agents=self.agents())
        return {"ok": True}

    def open_openrouter_keys(self) -> dict:
        import webbrowser
        webbrowser.open("https://openrouter.ai/settings/keys")
        return {"ok": True}

    def probe_agents(self) -> dict:
        """Test each provider in use in the background, then push an 'agents' event (status dots)."""
        def run():
            pids = {llm.resolve_role(r).get("provider", "") for r in _settings.ROLES}
            for pid in filter(None, pids):
                try:
                    llm.test_connection(pid)
                except Exception:
                    pass
            self.events_q.push("agents", agents=self.agents())
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    @staticmethod
    def _engine_upstream() -> Optional[dict]:
        """The Claude Code engine's upstream when that engine is selected, else None. With it selected the Coder
        agent IS this upstream (the proxy forwards every Claude Code request to it), so the two never disagree."""
        try:
            from coding_engine.coordinator import coordinator
            if coordinator.selected() != "claude_code":
                return None
            up = _settings.get().coding_engine()["upstream"]
            return dict(up) if up.get("provider") else None
        except Exception:
            return None

    def agents(self) -> List[dict]:
        cfgs = llm.configs()
        out = []
        engine_up = self._engine_upstream()
        for role in _settings.ROLES:
            r = _settings.get().role(role)
            same = role == "reviewer" and (r.get("use_planner") or not r.get("model"))
            eff = llm.resolve_role(role)
            if role == "coder" and engine_up:
                eff = {**eff, "provider": engine_up["provider"], "model": engine_up.get("model", "")}
            pid = eff.get("provider", "")
            cfg = cfgs.get(pid)
            local = bool(cfg and cfg.local)
            cached = llm.models_for(pid) if local else []
            out.append({"role": role, "same_as_planner": bool(same), "provider": pid,
                        "provider_name": cfgs[pid].name if pid in cfgs else pid, "model": eff.get("model", ""),
                        "online": llm.status.get(pid, ("",))[0] == "ok",
                        "local": local, "kind": cfg.kind if cfg else "",
                        "engine_upstream": bool(role == "coder" and engine_up),
                        "upstream_url": self._upstream_url(engine_up) if role == "coder" and engine_up else "",
                        # is the model on the server's list? None = unknown (nothing cached yet)
                        "loaded": (eff.get("model", "") in cached) if cached else None,
                        "num_ctx": eff.get("num_ctx") or 0,
                        "vram_gb": self.vram_gb(),
                        "reasoning": bool(llm.is_thinking_model(eff.get("model", "")) or "gpt-oss" in (eff.get("model", "") or "").lower()),
                        "warning": self._warning(role, eff, cfgs.get(pid)),
                        "fix": role == "coder" and bool(self._warning(role, eff, cfgs.get(pid)))
                        and eff.get("model") != RECOMMENDED_CODER})
        return out

    _vram_cache = (0.0, None)

    @staticmethod
    def vram_gb() -> Optional[float]:
        """Detected total GPU memory in GB (None without an NVIDIA GPU). nvidia-smi is slow: cached for 30 s."""
        t, v = Api._vram_cache
        if time.time() - t < 30:
            return v
        try:
            from telemetry import gpu_snapshot
            total = gpu_snapshot().get("vram_total") or 0
            v = round(total / 1024, 1) if total else None
        except Exception:
            v = None
        Api._vram_cache = (time.time(), v)
        return v

    @staticmethod
    def _upstream_url(up: dict) -> str:
        try:
            from coding_engine import config as ce_config
            return ce_config.base_url(up)
        except Exception:
            return ""

    def _sync_upstream(self, pid: str, model: str) -> str:
        """Point the Claude Code engine's upstream at provider `pid` and `model` ('' on success, else the reason).
        The same provider keeps its (possibly hand-edited) host and port; a new one starts from the provider's
        configured base URL, like Settings > Coding Engine does."""
        from coding_engine import config as ce_config
        S = _settings.get()
        cur = S.coding_engine()["upstream"]
        if cur.get("provider") == pid and cur.get("host"):
            up = {**cur, "model": model}
        else:
            parts = self.engine_provider_defaults(pid)
            if not parts:
                return f"unknown provider {pid}"
            up = {"provider": pid, "host": parts.get("host", ""), "port": parts.get("port"),
                  "scheme": parts.get("scheme", "http"), "path": parts.get("path", "/v1"), "model": model}
        up, err = ce_config.validate_upstream(up)
        if err:
            return err
        S.set_coding_engine(upstream=up)
        ce_config.write_proxy_upstream(up)              # a running proxy picks it up on the next request
        return ""

    @staticmethod
    def _warning(role, eff, cfg) -> str:
        """VRAM / reasoning-model warning for a local agent ('' when fine)."""
        if not cfg or not cfg.local:
            return ""
        import vram
        msgs = []
        w = vram.warning(eff.get("model", ""), eff.get("num_ctx") or 0, Api.vram_gb() or 8.0)
        if w:
            msgs.append(w)
        m = (eff.get("model") or "").lower()
        if role == "coder" and (llm.is_thinking_model(m) or "gpt-oss" in m):
            msgs.append(f"{eff.get('model')} is a reasoning model: as the local Coder it spends time and tokens "
                        f"thinking before each file.")
        return " ".join(msgs)

    def providers(self) -> List[dict]:
        return [{"id": pid, "name": c.name, "local": c.local, "kind": c.kind}
                for pid, c in llm.configs().items() if c.enabled]

    # ── usage per provider (title bar) ───────────────────────────────────────────────────────
    def provider_usage(self) -> List[dict]:
        """Every provider with what Tandem counted and the last rate limits it reported. No network."""
        import provider_usage as pu
        import providers as P
        import secrets_store
        now, out = time.time(), []
        for pid, c in llm.configs().items():
            seen = P.rate_limits.get(pid) or {}
            limits = {k: v for k, v in seen.items() if isinstance(v, dict) and v["limit"] > 0
                      and v["reset_at"] and v["reset_at"] > now}          # a window that has reset says nothing
            has_key = bool(c.needs_key and secrets_store.has_key(pid))
            out.append({"id": pid, "name": c.name, "local": c.local, "enabled": c.enabled, "needs_key": c.needs_key,
                        "has_key": has_key, "status": llm.status.get(pid, ("",))[0], "usage": pu.summary(pid),
                        "limits": limits, "has_account": pu.has_account(pid) and has_key})
        return out

    def provider_account(self, pid: str) -> dict:
        """The balance the provider itself reports (blocking: one or two requests)."""
        import provider_usage as pu
        import secrets_store
        cfg = llm.configs().get(pid)
        if cfg is None:
            return {"ok": False, "error": f"Unknown provider {pid}"}
        return pu.account(cfg, secrets_store.get_key(pid))

    def models(self, pid: str) -> List[str]:
        models = llm.models_for(pid)
        if not models:
            try:
                models = llm.fetch_models(pid)
            except Exception:
                models = []
        return models[:300]

    def models_info(self, pid: str, refresh: bool = False) -> dict:
        """Models with metadata for the picker: {"ok", "models": [{id, context, free, price_in, price_out,
        size_gb}], "error"}. Local servers are always asked live (a model loaded a minute ago must show up); cloud
        lists come from the cache unless `refresh`. Falls back to the cached ids when the server cannot be reached."""
        cfg = llm.configs().get(pid)
        if cfg is None:
            return {"ok": False, "models": [], "error": f"Unknown provider {pid}"}
        cached = llm.models_for(pid)
        if cached and not refresh and not cfg.local:
            return {"ok": True, "models": [{"id": m, "context": None, "free": is_free_id(m), "price_in": None,
                                            "price_out": None, "size_gb": None} for m in cached[:2000]]}
        try:
            info = llm.fetch_models_info(pid)
            return {"ok": True, "models": info[:2000]}
        except Exception as e:
            msg = redact.redact(str(getattr(e, "message", e)))
            return {"ok": False, "error": msg, "models": [{"id": m, "context": None, "free": is_free_id(m),
                                                         "price_in": None, "price_out": None, "size_gb": None}
                                                        for m in cached[:2000]]}

    _PREF_KEYS = ("model_recents", "fit_dismissed", "usage_all", "autoscroll")

    def pref_get(self, key: str) -> str:
        if key not in self._PREF_KEYS:
            return ""
        v = _settings.get().data.get("ui", {}).get("pref_" + key, "")
        return v if isinstance(v, str) else ""

    def pref_set(self, key: str, value: str) -> dict:
        """Small UI preferences (recent models, dismissed warnings) kept in settings: the page's own storage is a
        throw-away profile, so localStorage would forget them on the next launch."""
        if key not in self._PREF_KEYS or not isinstance(value, str) or len(value) > 20000:
            return {"ok": False}
        _settings.get().set_ui(**{"pref_" + key: value})
        return {"ok": True}

    def pick_gguf(self) -> dict:
        """File dialog for a .gguf; the role is pointed at the file's name (what llama-server reports as its model)."""
        import webview
        if not self._window:
            return {"ok": False, "error": "No window"}
        res = self._window.create_file_dialog(webview.OPEN_DIALOG, file_types=("GGUF models (*.gguf)", "All files (*.*)"))
        if not res:
            return {"ok": False}
        return {"ok": True, "path": res[0], "name": os.path.basename(res[0])}

    def _default_model(self, pid: str) -> str:
        """A model to start a provider on when the user picked the provider but no model yet."""
        cfg = llm.configs().get(pid)
        if cfg and getattr(cfg, "model", ""):
            return cfg.model
        try:
            return (self.models(pid) or [""])[0]
        except Exception:
            return ""

    def set_role(self, role: str, provider: str = "", model: str = "", same_as_planner: bool = False) -> dict:
        if role not in _settings.ROLES:
            return {"ok": False, "error": f"unknown role {role}"}
        S = _settings.get()
        if role == "reviewer" and same_as_planner:
            S.set_role(role, use_planner=True)
            return {"ok": True, "agents": self.agents()}
        cur = S.role(role)
        pid = provider or cur.get("provider", "")
        fields = {"use_planner": False, "provider": pid}
        if model:
            fields["model"] = model
        else:
            # Picking a provider on its own must still leave the role on a real model: a role with
            # a provider but no model resolves back to the Planner (llm.resolve_role), which is why
            # the Reviewer used to snap back to "Same as Planner" the moment you chose a provider.
            keep = cur.get("model", "") if pid == cur.get("provider", "") else ""
            fields["model"] = keep or self._default_model(pid)
        if not fields["model"]:
            return {"ok": False, "agents": self.agents(),
                    "error": f"No models available from {llm.configs().get(pid).name if pid in llm.configs() else pid}. "
                             f"Check the provider in Settings, then pick a model."}
        S.set_role(role, **fields)
        if role == "coder" and self._engine_upstream() is not None:
            err = self._sync_upstream(pid, fields["model"])      # the Coder is the engine's upstream
            if err:
                return {"ok": False, "agents": self.agents(), "error": f"Coder saved, but the engine upstream was not updated: {err}"}
        return {"ok": True, "agents": self.agents()}

    def use_recommended_coder(self) -> dict:
        return self.set_role("coder", "ollama", RECOMMENDED_CODER)

    def perf(self) -> dict:
        """CPU / GPU / VRAM / RAM % plus temperatures and power (nvidia-smi can take ~1 s: called on a timer)."""
        import psutil
        from telemetry import cpu_power_estimate, cpu_temperature, gpu_snapshot
        try:
            cpu_pw, cpu_pct = cpu_power_estimate()
        except Exception:
            cpu_pw, cpu_pct = 0.0, psutil.cpu_percent()
        g = gpu_snapshot()
        vram_pct = round(100 * g["vram_used"] / g["vram_total"]) if g["vram_total"] else None
        mem = psutil.virtual_memory()
        return {"cpu": round(cpu_pct), "gpu": g["util"] if g["vram_total"] else None,      # no NVIDIA card: nothing to show
                "vram": vram_pct, "ram": round(mem.percent),
                "ram_text": f"{(mem.total - mem.available) / 2**30:.1f} of {mem.total / 2**30:.0f} GB", "cpu_cores": psutil.cpu_count() or 0,
                "vram_text": f"{g['vram_used'] / 1024:.1f} / {g['vram_total'] / 1024:.0f} GB" if g["vram_total"] else "n/a",
                "vram_total_gb": round(g["vram_total"] / 1024, 1) if g["vram_total"] else None,
                "gpu_temp": g["temp"], "cpu_temp": cpu_temperature(), "power": round(cpu_pw + g["power"], 1)}

    def memory(self) -> dict:
        from memory import load_memory
        m = load_memory(self.ui.current_workspace_path)
        last = (m["sessions"][-1].get("goal", "") if m["sessions"] and isinstance(m["sessions"][-1], dict) else "")
        return {"sessions": len(m["sessions"]), "files": len(m["files_created"]), "facts": list(m["facts"])[-20:],
                "last_goal": redact.redact(str(last))[:200]}

    def events(self) -> dict:
        ui = self.ui
        return {"events": self.events_q.drain(), "running": ui.running, "tokens": ui.tokens,
                "elapsed": round(time.time() - ui.run_started, 1) if ui.run_started else 0}

    # ── runs ─────────────────────────────────────────────────────────────────────
    def run(self, goal: str, goal_type: str = "Write code", hints: str = "") -> dict:
        """One coding task. The coordinator picks the execution backend (Settings > Local Coding Engine): the
        built-in agent runs exactly as before (Planner, plan review, Coder with Tandem's read/write tools);
        Claude Code CLI runs headless through Tandem's fixed proxy."""
        from coding_engine.base import BackendError
        from coding_engine.coordinator import coordinator
        goal = (goal or "").strip()
        if not goal:
            return {"ok": False, "error": "Type what you want to build first."}
        if self.ui.running:
            return {"ok": False, "error": "A run is already in progress."}
        backend = coordinator.selected()
        goal_type = goal_type if goal_type in GOAL_TYPES else "Write code"
        from coding_engine import fullstack
        hints = fullstack.mode_hint(goal, hints, goal_type)
        self.ui._stop_requested = False
        self.ui.tokens = 0
        self.ui.set_running(True)
        if backend == "builtin":
            self.ui.log_ai_status("Planning", "the Planner is deciding what the goal needs")
        else:
            self.ui.log_ai_status("Claude Code", "starting the Claude Code CLI")
        self.ui.ev.push("goal", text=goal, goal_type=goal_type, backend=backend)
        try:
            coordinator.start(self.ui, goal, goal_type, hints or "", backend=backend)
        except BackendError as e:
            self.ui.set_running(False)
            return {"ok": False, "error": e.message}
        return {"ok": True, "backend": backend}

    def stop(self) -> dict:
        from coding_engine.coordinator import coordinator
        self.ui._stop_requested = True
        self.ui.log_terminal("Stop requested.")
        coordinator.stop()
        return {"ok": True}

    def approve_plan(self) -> dict:
        return {"ok": self.ui.approve_plan()}

    def reject_plan(self) -> dict:
        return {"ok": self.ui.reject_plan()}

    def answer(self, qid: str, choice: str) -> dict:
        return {"ok": self.ui.answer(qid, choice)}

    # ── run options ──────────────────────────────────────────────────────────────
    def set_option(self, key: str, value: str) -> dict:
        S = _settings.get()
        if key == "tier" and value in S.tier_labels():
            S.data["ui"]["tier"] = value
        elif key == "run_mode" and value in RUN_MODES:
            S.data["ui"]["run_mode"] = value
        elif key == "engine" and value in ENGINES:
            S.set_orchestration(engine=value)
            return {"ok": True}
        else:
            return {"ok": False}
        S.save()
        return {"ok": True}

    # ── window (frameless) ────────────────────────────────────────────────────────
    def window_action(self, action: str) -> dict:
        w = self._window
        if w is None:
            return {"ok": False}
        if action == "minimize":
            w.minimize()
        elif action == "maximize":
            self._toggle_maximized(w)
        elif action == "close":
            self.ui._stop_requested = True
            self.shutdown()
            w.destroy()
        return {"ok": True}

    def _toggle_maximized(self, w, only_fix: bool = False) -> None:
        """Fill the screen without the taskbar. Windows lets a frameless window that is really maximized cover the
        taskbar, so the window is sized to the work area instead. only_fix: Windows itself maximized it (Win+Up)."""
        form = getattr(w, "native", None)
        if form is None or not hasattr(form, "WindowState"):          # not the WinForms backend
            if not only_fix:
                (w.restore if getattr(self, "_max", False) else w.maximize)()
                self._max = not getattr(self, "_max", False)
            return
        from System import Action
        from System.Drawing import Rectangle
        from System.Windows.Forms import FormWindowState, Screen

        def run():
            screen = Screen.FromControl(form)
            a, full = screen.WorkingArea, screen.Bounds
            # a taskbar that hides itself needs a free edge to come back from
            area = Rectangle(a.X, a.Y, a.Width, a.Height - (2 if a.Height == full.Height and a.Width == full.Width else 0))
            now = form.RestoreBounds if form.WindowState == FormWindowState.Maximized else form.Bounds
            if form.WindowState == FormWindowState.Maximized:
                form.WindowState = FormWindowState.Normal
            elif only_fix:
                return
            elif now.Equals(area):
                old = getattr(self, "_normal_bounds", None)
                if old is None or not any(s.WorkingArea.IntersectsWith(old) for s in Screen.AllScreens):
                    wd, ht = area.Width * 3 // 4, area.Height * 3 // 4
                    old = Rectangle(area.X + (area.Width - wd) // 2, area.Y + (area.Height - ht) // 2, wd, ht)
                form.Bounds = old
                return
            if not (now.Width == area.Width and now.Height == area.Height):       # not a filled window that was dragged
                self._normal_bounds = now
            form.Bounds = area
        form.BeginInvoke(Action(run))

    def backdrop(self, width: int = 1920, height: int = 1080) -> Optional[dict]:
        import wallpaper
        w, h = max(640, min(int(width), 2560)), max(400, min(int(height), 1600))
        cfg = _settings.get().wallpaper()
        b = wallpaper.web_backdrop(cfg, (w, h))
        if b is not None:
            b["preset"] = "" if cfg.get("path") else cfg.get("preset", "")
        return b

    # ── settings sheet ────────────────────────────────────────────────────────────
    def settings_get(self) -> dict:
        """Everything the Settings sheet shows. Keys are reported only as present/absent, never as values."""
        import secrets_store
        import wallpaper
        S = _settings.get()
        provs = []
        for pid, c in S.provider_configs().items():
            provs.append({"id": pid, "name": c.name, "kind": c.kind, "base_url": c.base_url, "enabled": c.enabled,
                          "local": c.local, "needs_key": c.needs_key, "builtin": c.builtin, "note": c.note,
                          "has_key": bool(c.needs_key and secrets_store.has_key(pid))})
        presets = []
        for name in wallpaper.PRESETS:
            try:
                presets.append({"name": name, "thumb": _img_data_url(wallpaper.thumbnail({"preset": name, "blur": 6, "dim": 0.2}, (160, 90)))})
            except Exception:
                presets.append({"name": name, "thumb": ""})
        return {"providers": provs, "wallpaper": S.wallpaper(), "presets": presets,
                "ui": {k: v for k, v in S.data.get("ui", {}).items() if isinstance(v, (bool, int, float, str)) and not k.startswith("pref_")},
                "keep_alive": S.keep_alive, "workspace": self.ui.current_workspace_path,
                "design": self._design_info(), "agent": self._agent_info()}

    # ── agent tools: command approval + TANDEM.md ─────────────────────────────────────────────────────────────
    def _agent_info(self) -> dict:
        import agent_tools
        ws = self.ui.current_workspace_path
        rules = agent_tools.load_rules(ws)
        return {"command_mode": rules["mode"], "project_allow": [r for r in rules["allow"]],
                "instructions": [n for n in agent_tools.INSTRUCTION_FILES if (Path(ws) / n).is_file()]}

    def set_command_mode(self, mode: str) -> dict:
        if mode not in ("ask", "allow_all", "deny_unlisted"):
            return {"ok": False}
        S = _settings.get()
        with S._lock:
            S.data.setdefault("permissions", {})["mode"] = mode
            S.save()
        return {"ok": True, "agent": self._agent_info()}

    def permissions_get(self) -> dict:
        """Settings > Permissions: every rule with its scope, the mode, and the built-in lists (read-only)."""
        import permissions
        ws = self.ui.current_workspace_path
        rules = permissions.all_rules(ws)
        return {"mode": permissions.mode(), "workspace": os.path.basename(ws),
                "rules": [{"kind": k, "rule": r, "scope": s} for k in permissions.KINDS for r, s in rules[k]],
                "safe": [f"Bash({c})" for c in permissions.SAFE_COMMANDS],
                "deny": [f"Bash({c})" for c in permissions.DENY_COMMANDS]}

    def hooks_get(self) -> dict:
        import hooks
        ws = self.ui.current_workspace_path
        rows = hooks.configured(ws)
        return {"hooks": rows, "trusted": hooks.is_trusted(ws), "events": list(hooks.EVENTS),
                "project_hooks": any(r["scope"] in ("project", "local") for r in rows)}

    def hooks_file(self) -> dict:
        """The project's shared .tandem/settings.json, created with an example hook (disabled until edited)."""
        p = Path(self.ui.current_workspace_path) / ".tandem" / "settings.json"
        data = {}
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                return {"ok": True, "path": ".tandem/settings.json"}       # open it as is so the user can fix it
        if "hooks" not in data:
            data["hooks"] = {"_example_PreToolUse": [{"matcher": "run_command", "if": "Bash(rm *)", "hooks": [
                {"type": "command", "command": "python -c \"import sys; print('no rm here', file=sys.stderr); "
                 "sys.exit(2)\"", "timeout": 10}]}]}
            data["_hooks_help"] = ("Rename _example_PreToolUse to PreToolUse to enable it. Events: SessionStart, "
                                   "UserPromptSubmit, PreToolUse, PostToolUse, StepDone, Stop. Exit 2 = block "
                                   "(stderr is the reason), exit 0 = continue, stdout JSON {\"context\": \"...\"} "
                                   "adds context.")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(json.dumps(data, indent=2), encoding="utf-8")
        return {"ok": True, "path": ".tandem/settings.json"}

    def set_trust(self, trusted: bool) -> dict:
        import hooks
        import settings as S_
        ws = self.ui.current_workspace_path
        if trusted:
            hooks.set_trusted(ws, True)
        else:
            hooks._session_trust[hooks._norm(ws)] = False
            S = S_.get()
            with S._lock:
                lst = S.data.get("trusted_folders") or []
                if hooks._norm(ws) in lst:
                    lst.remove(hooks._norm(ws))
                S.save()
        return self.hooks_get()

    def permission_add(self, scope: str, kind: str, rule: str) -> dict:
        import permissions
        why = permissions.save_rule(self.ui.current_workspace_path, scope, kind, rule)
        return {"ok": not why, "error": why, **self.permissions_get()}

    def permission_remove(self, scope: str, kind: str, rule: str) -> dict:
        import permissions
        ok = permissions.remove_rule(self.ui.current_workspace_path, scope, kind, rule)
        return {"ok": ok, **self.permissions_get()}

    def instructions_file(self) -> dict:
        """The project's TANDEM.md (created with a starter if missing); the page opens it in the Editor."""
        p = Path(self.ui.current_workspace_path) / "TANDEM.md"
        if not p.is_file():
            p.write_text("# Instructions for this project\n\n"
                         "Every agent reads this file before it plans, writes code or reviews. Keep it short and "
                         "specific. Delete these example lines and write your own.\n\n"
                         "- Use vanilla HTML, CSS and JavaScript (no frameworks) unless I say otherwise.\n"
                         "- Keep the existing colour tokens; do not add new colours.\n"
                         "- Every page must work at 375px wide.\n", encoding="utf-8")
            self.events_q.push("files_changed")
        return {"ok": True, "path": "TANDEM.md"}

    def _design_info(self) -> dict:
        import design_intel
        S = _settings.get()
        info = {"uiux_on": bool(S.design.get("use_skill", True)), "uiux_installed": design_intel.is_installed(),
                "reactbits_on": bool(S.design.get("use_reactbits", True)), "uiux_version": ""}
        try:
            from config import UIUX_SKILL_DIR
            info["uiux_version"] = (Path(UIUX_SKILL_DIR) / "BUNDLED.txt").read_text(encoding="utf-8").split("\n")[0]
        except OSError:
            pass
        info["image_providers"] = self._image_providers()
        return info

    # ── Settings > Design: stock photo providers (keys live in the OS keychain as img_<pid>) ───────────────────
    def _image_providers(self) -> list:
        import images
        import secrets_store
        cfg = _settings.get().data.get("images") or {}
        out = []
        for pid in images.ORDER:
            p = images.POLICIES[pid]
            out.append({"id": pid, "name": p.name, "needs_key": p.needs_key, "key_url": p.key_url, "note": p.note,
                        "rate": p.rate, "hotlink": p.hotlink, "site": p.site,
                        "enabled": bool((cfg.get(pid) or {}).get("enabled", True)),
                        "has_key": bool(p.needs_key and secrets_store.has_key(images.key_id(pid)))})
        return out

    # ── left panel > Images: the photo source tried first, and the model that checks each photo ───────────────
    def image_settings(self) -> dict:
        """No network: the automatic model is only named once a build (or Test) has looked it up."""
        import vision
        cfg = _settings.get().data.get("images") or {}
        v = cfg.get("vision") or {}
        pid = str(v.get("provider") or "")
        c = llm.configs().get(pid)
        return {"source": cfg.get("source") or "", "sources": [
                    {k: p[k] for k in ("id", "name", "needs_key", "has_key", "enabled")} for p in self._image_providers()],
                "check": {"provider": pid, "model": str(v.get("model") or ""), "provider_name": c.name if c else "",
                          "online": pid in ("", vision.OFF) or bool(c and c.enabled),
                          "auto_model": vision._auto.get("model", "")}}

    def set_image_source(self, pid: str = "") -> dict:
        import images
        import secrets_store
        if pid and pid not in images.PROVIDERS:
            return {"ok": False, "error": "unknown image provider"}
        if pid and images.POLICIES[pid].needs_key and not secrets_store.has_key(images.key_id(pid)):
            return {"ok": False, "error": f"{images.POLICIES[pid].name} needs an API key first. Add it in Settings > Design.",
                    "needs_key": True}
        S = _settings.get()
        with S._lock:
            cfg = S.data.setdefault("images", {})
            cfg["source"] = pid
            if pid:
                cfg.setdefault(pid, {})["enabled"] = True
            S.save()
        return {"ok": True, "images": self.image_settings()}

    def set_image_check(self, provider: str = "", model: str = "") -> dict:
        """provider '' = automatic (a free OpenRouter vision model), 'off' = no check, else one of the providers."""
        import vision
        if provider not in ("", vision.OFF) and provider not in llm.configs():
            return {"ok": False, "error": f"Unknown provider {provider}"}
        S = _settings.get()
        with S._lock:
            S.data.setdefault("images", {})["vision"] = {
                "provider": provider, "model": model if provider not in ("", vision.OFF) else ""}
            S.save()
        vision.forget_capability()
        return {"ok": True, "images": self.image_settings()}

    def image_models(self, pid: str, refresh: bool = False) -> dict:
        """models_info for the photo check: only models that read images, when the provider says which do."""
        r = self.models_info(pid, True)                  # the cached list has no image information
        known = [m for m in r.get("models") or [] if m.get("images") and m.get("text_out") is not False]
        return {**r, "models": known, "filtered": True} if known else {**r, "filtered": False}

    def test_image_check(self) -> dict:
        import vision
        msg = redact.redact(vision.test())
        return {"ok": msg.startswith("OK"), "message": msg, "images": self.image_settings()}

    def set_image_provider(self, pid: str, enabled: bool) -> dict:
        import images
        if pid not in images.PROVIDERS:
            return {"ok": False}
        S = _settings.get()
        with S._lock:
            S.data.setdefault("images", {}).setdefault(pid, {})["enabled"] = bool(enabled)
            S.save()
        return {"ok": True, "design": self._design_info()}

    def set_image_key(self, pid: str, key: str) -> dict:
        """Saves under the img_<pid> credential id, so an image key can never overwrite a model provider's."""
        import images
        if pid not in images.PROVIDERS:
            return {"ok": False, "error": "unknown image provider"}
        if not images.POLICIES[pid].needs_key:
            return {"ok": False, "error": f"{images.POLICIES[pid].name} needs no API key"}
        return self.set_key(images.key_id(pid), key)

    def open_image_key_page(self, pid: str) -> dict:
        """Opens that provider's own 'get an API key' page. Only the URLs in images.POLICIES can be opened, so
        the page cannot use this to launch a browser at an arbitrary address."""
        import webbrowser
        import images
        url = images.POLICIES[pid].key_url if pid in images.POLICIES else ""
        if not url.startswith("https://"):
            return {"ok": False}
        webbrowser.open(url)
        return {"ok": True}

    def test_image_provider(self, pid: str) -> dict:
        import images
        if pid not in images.PROVIDERS:
            return {"ok": False, "message": "unknown image provider"}
        msg = images.test_provider(pid)                     # already redacted, and never echoes the key
        return {"ok": msg.startswith("OK"), "message": msg}

    def set_design(self, key: str, value) -> dict:
        """Settings > Design switches. uiux = UI/UX Pro Max design intelligence (on by default)."""
        field = {"uiux": "use_skill", "reactbits": "use_reactbits"}.get(key)
        if not field:
            return {"ok": False}
        _settings.get().set_design(**{field: bool(value)})
        return {"ok": True, "design": self._design_info()}

    def set_provider(self, pid: str, enabled: Optional[bool] = None, base_url: Optional[str] = None) -> dict:
        fields = {}
        if enabled is not None:
            fields["enabled"] = bool(enabled)
        if base_url is not None:
            fields["base_url"] = str(base_url).strip()
        _settings.get().set_provider(pid, **fields)
        return {"ok": True}

    def set_key(self, pid: str, key: str) -> dict:
        """Stored in the OS keychain (secrets_store), never in settings.json; the value is never sent back."""
        import secrets_store
        key = (key or "").strip()
        try:
            if key:
                secrets_store.set_key(pid, key)
            else:
                secrets_store.delete_key(pid)
        except Exception as e:
            return {"ok": False, "error": redact.redact(str(e))}
        return {"ok": True, "has_key": bool(key)}

    def test_provider(self, pid: str) -> dict:
        try:
            ok, status, msg = llm.test_connection(pid)
        except Exception as e:
            ok, status, msg = False, 0, str(e)
        self.events_q.push("agents", agents=self.agents())
        return {"ok": bool(ok), "status": status, "message": redact.redact(str(msg))[:300]}

    def set_wallpaper(self, fields: dict) -> dict:
        allowed = {"preset", "blur", "dim", "reduce_effects", "path"}
        f = {k: v for k, v in (fields or {}).items() if k in allowed}
        if f.get("preset"):
            import wallpaper
            f["path"] = ""
            f.update(wallpaper.PRESETS.get(f["preset"], {}).get("look", {}))   # the blur/dim it is designed for
        return _settings.get().set_wallpaper(**f)

    def pick_wallpaper(self) -> dict:
        import wallpaper
        import webview
        if not self._window:
            return {"ok": False}
        res = self._window.create_file_dialog(webview.OPEN_DIALOG, file_types=("Images (*.png;*.jpg;*.jpeg;*.webp)",))
        if not res:
            return {"ok": False}
        S = _settings.get()
        rev = int(S.wallpaper().get("rev", 0)) + 1
        try:
            path = wallpaper.import_image(res[0], rev)
        except Exception as e:
            return {"ok": False, "error": str(e)}
        return {"ok": True, "wallpaper": S.set_wallpaper(path=path, preset="", rev=rev)}

    def set_ui(self, key: str, value) -> dict:
        if key not in ("reduce_motion", "show_hints"):
            return {"ok": False}
        _settings.get().set_ui(**{key: bool(value)})
        return {"ok": True}

    def open_folder(self) -> dict:
        os.startfile(self.ui.current_workspace_path)  # noqa: S606 - the user's own build folder
        return {"ok": True}

    def new_workspace(self) -> dict:
        if self.ui.running:
            return {"ok": False, "error": "Stop the current run first."}
        self.ui.current_workspace_path = str(new_build_workspace())
        self.ui.changes.clear()
        self.events_q.push("workspace", workspace=self.ui.current_workspace_path,
                           workspace_name=os.path.basename(self.ui.current_workspace_path))
        self.events_q.push("files_changed")
        return {"ok": True, "workspace": self.ui.current_workspace_path}

    def choose_workspace(self) -> dict:
        import webview
        if self.ui.running or not self._window:
            return {"ok": False, "error": "Stop the current run first." if self.ui.running else ""}
        res = self._window.create_file_dialog(webview.FOLDER_DIALOG)
        if not res:
            return {"ok": False}
        self.ui.current_workspace_path = str(res[0] if isinstance(res, (list, tuple)) else res)
        self.ui.changes.clear()
        self.events_q.push("workspace", workspace=self.ui.current_workspace_path,
                           workspace_name=os.path.basename(self.ui.current_workspace_path))
        self.events_q.push("files_changed")
        return {"ok": True}

    # ── workspace files (inspector, editor) ───────────────────────────────────────
    SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".idea"}

    def _abs(self, rel: str) -> Path:
        root = Path(self.ui.current_workspace_path).resolve()
        p = (root / (rel or "")).resolve()
        if p != root and root not in p.parents:
            raise ValueError("path is outside the workspace")
        return p

    def _rel(self, p) -> str:
        return os.path.relpath(p, self.ui.current_workspace_path).replace(os.sep, "/")

    def files(self) -> List[dict]:
        root, out = self.ui.current_workspace_path, []
        for d, dirs, fnames in os.walk(root):
            dirs[:] = sorted(x for x in dirs if x not in self.SKIP_DIRS and not x.startswith(".tandem"))
            rd = os.path.relpath(d, root).replace(os.sep, "/")
            if rd != ".":
                out.append({"path": rd, "dir": True})
            for f in sorted(fnames):
                try:
                    size = os.path.getsize(os.path.join(d, f))
                except OSError:
                    size = 0
                out.append({"path": f if rd == "." else f"{rd}/{f}", "dir": False, "size": size})
            if len(out) > 3000:
                break
        return out

    def read_file(self, rel: str) -> dict:
        try:
            p = self._abs(rel)
            if p.stat().st_size > 2_000_000:
                return {"ok": False, "error": "File is larger than 2 MB."}
            raw = p.read_bytes()
            if b"\0" in raw[:4096]:
                return {"ok": False, "error": "Binary file."}
            return {"ok": True, "path": rel, "text": raw.decode("utf-8", errors="replace")}
        except (OSError, ValueError) as e:
            return {"ok": False, "error": str(e)}

    def save_file(self, rel: str, text: str) -> dict:
        try:
            import write_guard
            write_guard.atomic_write(self._abs(rel), text)
            self.events_q.push("files_changed")
            return {"ok": True}
        except (OSError, ValueError) as e:
            return {"ok": False, "error": str(e)}

    # ── changes / diff ────────────────────────────────────────────────────────────
    def changes(self) -> List[dict]:
        from diff_util import build_diff
        with self.ui._changes_lock:
            items = list(self.ui.changes.values())
        out = []
        for ch in sorted(items, key=lambda c: -c.get("t", 0)):
            _rows, a, r = build_diff(ch["before"], ch["after"])
            out.append({"path": self._rel(ch["path"]), "added": a, "removed": r, "status": ch["status"],
                        "new": ch["before"] is None})
        return out

    def _change(self, rel: str):
        return self.ui.changes.get(os.path.normcase(str(self._abs(rel))))

    def diff(self, rel: str) -> dict:
        from diff_util import build_diff
        try:
            ch = self._change(rel)
        except ValueError as e:
            return {"ok": False, "error": str(e)}
        if not ch:
            return {"ok": False, "error": "No recorded change for this file."}
        rows, a, r = build_diff(ch["before"], ch["after"])
        return {"ok": True, "path": rel, "added": a, "removed": r, "status": ch["status"], "new": ch["before"] is None,
                "rows": [{"k": k, "o": o, "n": n, "t": redact.redact(t)} for k, o, n, t in rows[:5000]]}

    def decide_change(self, rel: str, accept: bool) -> dict:
        """accept keeps the file; reject restores the original (deletes it if the agent created it).
        rel '*' applies to every pending change."""
        import write_guard
        if rel == "*":
            targets = [c for c in self.ui.changes.values() if c["status"] == "pending"]
        else:
            targets = [self._change(rel)]
        for ch in filter(None, targets):
            if not accept:
                try:
                    if ch["before"] is None:
                        if os.path.exists(ch["path"]):
                            os.remove(ch["path"])
                    else:
                        write_guard.atomic_write(Path(ch["path"]), ch["before"])
                except OSError as e:
                    return {"ok": False, "error": str(e)}
            ch["status"] = "accepted" if accept else "rejected"
        self.events_q.push("files_changed")
        return {"ok": True, "changes": self.changes()}

    # ── Local Coding Engine (Settings > Local Coding Engine) ─────────────────────────────────────────
    def engine_get(self) -> dict:
        """Backend choice, the CLI, the fixed proxy endpoint and its state, the upstream. Keys are only ever
        reported as saved / missing / not needed."""
        from coding_engine import cli as cc_cli, config as ce_config
        from coding_engine.coordinator import BACKENDS, coordinator
        from coding_engine.proxy_manager import manager
        from proxy import config as pc
        S = _settings.get()
        eng = S.coding_engine()
        up = dict(eng["upstream"])
        _, err = ce_config.validate_upstream(up)
        provs = [{"id": pid, "name": c.name, "kind": c.kind, "local": c.local, "needs_key": c.needs_key}
                 for pid, c in S.provider_configs().items()]
        try:
            task = coordinator.status()
        except Exception:
            task = None
        return {"backend": eng["backend"], "backends": BACKENDS, "endpoint": pc.BASE_URL,
                "cli": cc_cli.detect(), "proxy": manager.status(), "claude": eng["claude"],
                "upstream": up, "upstream_url": "" if err else ce_config.base_url(up), "upstream_error": err,
                "credential": ce_config.credential_status(up.get("provider", "")), "providers": provs,
                "task": json.loads(json.dumps(task, default=str)) if task else None,
                "orphans": getattr(self, "_orphans", [])}

    def engine_set(self, fields: dict) -> dict:
        from coding_engine import config as ce_config
        f = dict(fields or {})
        S = _settings.get()
        backend = f.get("backend")
        if backend is not None and backend not in ("builtin", "claude_code"):
            return {"ok": False, "error": f"unknown backend {backend}"}
        if backend and self.ui.running:
            return {"ok": False, "error": "Stop the current run before switching the coding engine."}
        upstream = None
        if isinstance(f.get("upstream"), dict):
            merged = dict(S.coding_engine()["upstream"])
            merged.update(f["upstream"])
            upstream, err = ce_config.validate_upstream(merged)
            if err:
                return {"ok": False, "error": err}
        claude = None
        if isinstance(f.get("claude"), dict):
            claude = {}
            if "fix_rounds" in f["claude"]:
                try:
                    claude["fix_rounds"] = max(0, min(int(f["claude"]["fix_rounds"]), 5))
                except (TypeError, ValueError):
                    return {"ok": False, "error": "fix rounds must be a number"}
            for k in ("timeout_min", "idle_timeout_min"):
                if k in f["claude"]:
                    try:
                        claude[k] = max(1, min(int(f["claude"][k]), 24 * 60))
                    except (TypeError, ValueError):
                        return {"ok": False, "error": f"{k} must be a number of minutes"}
            for k in ("run_tests", "stop_proxy_on_exit", "planner_spec", "code_review", "subagents"):
                if k in f["claude"]:
                    claude[k] = bool(f["claude"][k])
        S.set_coding_engine(backend=backend, upstream=upstream, claude=claude)
        if upstream is not None:
            ce_config.write_proxy_upstream(upstream)       # a running proxy picks it up on the next request
        if upstream is not None or backend:
            self.events_q.push("agents", agents=self.agents())      # the Coder row follows the upstream
        return {"ok": True, "engine": self.engine_get()}

    def engine_provider_defaults(self, pid: str) -> dict:
        from coding_engine import config as ce_config
        d = ce_config.preset_parts(pid)
        if pid == "llamacpp":
            d["port"] = 9931                                 # Tandem's llama.cpp default for the coding engine
        return d

    def proxy_action(self, action: str) -> dict:
        """start | stop | restart | status | test (is the proxy answering on its fixed endpoint)."""
        from coding_engine import config as ce_config
        from coding_engine.proxy_manager import ProxyError, manager
        try:
            if action in ("start", "restart"):
                up, err = ce_config.validate_upstream(_settings.get().coding_engine()["upstream"])
                if not err:
                    ce_config.write_proxy_upstream(up)
            if action == "start":
                st = manager.ensure_running()
            elif action == "stop":
                if self.ui.running:
                    return {"ok": False, "error": "A task is running; stop it first."}
                st = manager.stop()
            elif action == "restart":
                if self.ui.running:
                    return {"ok": False, "error": "A task is running; stop it first."}
                st = manager.restart()
            elif action == "test":
                h = manager.health()
                if h["state"] != "running":
                    return {"ok": False, "message": h.get("message") or "The proxy is stopped. Start it first.",
                            "proxy": manager.status()}
                st = manager.status()
                if st["state"] != "running":
                    return {"ok": False, "message": st.get("message", ""), "proxy": st}
                return {"ok": True, "message": f"Tandem proxy {h.get('version')} answering on "
                                               f"{h.get('endpoint')} (PID {h.get('pid')})", "proxy": st}
            else:
                st = manager.status()
            return {"ok": True, "proxy": st}
        except ProxyError as e:
            return {"ok": False, "error": e.message, "kind": e.kind, "proxy": manager.status()}

    def upstream_test(self, probe: bool = True) -> dict:
        """Through the proxy (starting it if needed): is the server up, is the model served, are tools accepted."""
        from coding_engine import config as ce_config
        from coding_engine.proxy_manager import ProxyError, manager
        up, err = ce_config.validate_upstream(_settings.get().coding_engine()["upstream"])
        if err:
            return {"ok": False, "message": err}
        ce_config.write_proxy_upstream(up)
        try:
            manager.ensure_running()
        except ProxyError as e:
            return {"ok": False, "message": e.message}
        r = manager.test(probe=bool(probe) and bool(up.get("model")))
        r["message"] = redact.redact(str(r.get("message", "")))
        return json.loads(json.dumps(r, default=str))

    def engine_task(self) -> dict:
        from coding_engine.coordinator import coordinator
        return json.loads(json.dumps(coordinator.status() or {}, default=str))

    def engine_resume(self, prompt: str) -> dict:
        from coding_engine.base import BackendError
        from coding_engine.coordinator import coordinator
        prompt = (prompt or "").strip()
        if not prompt:
            return {"ok": False, "error": "Say what Claude Code should do next."}
        if self.ui.running:
            return {"ok": False, "error": "A run is already in progress."}
        self.ui._stop_requested = False
        self.ui.set_running(True)
        try:
            coordinator.resume(self.ui, prompt)
        except BackendError as e:
            self.ui.set_running(False)
            return {"ok": False, "error": e.message}
        return {"ok": True}

    def shutdown(self) -> None:
        """Window closing: end a running Claude Code task, and the proxy if this Tandem started it."""
        try:
            from coding_engine.coordinator import coordinator
            coordinator.stop()
        except Exception:
            pass
        try:
            from coding_engine.proxy_manager import manager
            if _settings.get().coding_engine()["claude"].get("stop_proxy_on_exit", True):
                manager.shutdown_if_managed()
        except Exception:
            pass

    # ── model monitor ─────────────────────────────────────────────────────────────
    def monitor(self, limit: int = 400) -> dict:
        """Drain the engine's monitor bus (what each model receives and returns; the bus already redacts)."""
        from monitor import bus
        out = []
        while len(out) < limit:
            try:
                ev = dict(bus.q.get_nowait())
            except Exception:
                break
            for k in ("prompt", "text", "thinking", "raw", "result"):
                top = 120000 if k == "text" else 20000       # a whole plan: the page draws it as steps
                if isinstance(ev.get(k), str) and len(ev[k]) > top:
                    ev[k] = ev[k][:top] + "\n... [truncated in view]"
            out.append(ev)
        return {"events": json.loads(json.dumps(out, default=str)), "state": dict(bus.state),
                "tokens": dict(bus.tokens_by_role)}

    # ── visual QA ─────────────────────────────────────────────────────────────────
    SHOT_VIEW_WIDTH = 520          # the page shows thumbnails; full-size bytes would bloat every poll

    def visual_qa(self, shots: bool = True) -> dict:
        """Everything the Visual QA view shows: the design specification, the screenshots of the last
        round (as data URIs), the issues, the four quality scores, the assets and the round history.

        Reads state the engine already recorded; it never takes a screenshot or calls a model here.
        `shots=False` returns the same report without image bytes, for cheap polling."""
        import quality
        import visual_cache
        ui = self.ui
        rnd = dict(getattr(ui, "visual_round", None) or {})
        rep = dict(getattr(ui, "quality_report", None) or {})
        if not rep and self.ui.current_workspace_path:
            rep = quality.load(self.ui.current_workspace_path)        # a report from an earlier session
        vps = []
        for v in rnd.get("viewports") or []:
            item = {k: v.get(k) for k in ("viewport", "changed", "diff", "regression", "bytes", "sent_bytes")}
            if shots:
                item["shot"] = self._shot_uri(v.get("shot"))
                item["previous"] = self._shot_uri(v.get("previous"))
            vps.append(item)
        assets = []
        for r in (getattr(ui, "image_result", None) or {}).values():
            assets.append({"purpose": getattr(r, "purpose", ""), "src": getattr(r, "src", ""),
                           "alt": getattr(r, "alt", ""), "provider": getattr(r, "provider", ""),
                           "width": getattr(r, "width", 0), "height": getattr(r, "height", 0),
                           "fallback": bool(getattr(r, "fallback", False))})
        hist = [{"cached": bool(h.get("cached")), "viewports": len(h.get("viewports") or []),
                 "fixes": len(h.get("fixes") or []),
                 "regressions": sum(1 for v in h.get("viewports") or [] if v.get("regression"))}
                for h in (getattr(ui, "visual_history", None) or [])]
        brief = getattr(ui, "design_brief", None) or {}
        return {"ok": True, "cached": bool(rnd.get("cached")), "has_round": bool(rnd),
                "brief": json.loads(json.dumps(brief, default=str)),
                "viewports": vps, "fixes": rnd.get("fixes") or [], "scores": rep.get("scores") or {},
                "not_measured": rep.get("not_measured") or [], "assets": assets, "history": hist,
                "max_shot_width": visual_cache.MAX_WIDTH}

    def _shot_uri(self, path: str) -> str:
        """A screenshot on disk as a small JPEG data URI. "" when there is none or it cannot be read."""
        import base64
        import visual_cache
        if not path:
            return ""
        try:
            p = Path(path)
            if not p.is_file() or p.stat().st_size > 30_000_000:
                return ""
            payload, mime = visual_cache.shrink(p.read_bytes(), self.SHOT_VIEW_WIDTH, 70)
        except (OSError, ValueError):
            return ""
        return f"data:{mime};base64," + base64.b64encode(payload).decode("ascii")

    # ── terminal ──────────────────────────────────────────────────────────────────
    def terminal_run(self, command: str) -> dict:
        """Run a command the user typed, in the workspace; output streams back as 'term' events."""
        import subprocess
        command = (command or "").strip()
        if not command:
            return {"ok": False}
        if getattr(self, "_proc", None) is not None and self._proc.poll() is None:
            return {"ok": False, "error": "A command is still running."}

        def run():
            code = -1
            try:
                self._proc = subprocess.Popen(command, shell=True, cwd=self.ui.current_workspace_path,
                                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                              encoding="utf-8", errors="replace")
                for line in self._proc.stdout:
                    self.events_q.push("term", text=redact.redact(line.rstrip("\n")))
                code = self._proc.wait()
            except OSError as e:
                self.events_q.push("term", text=str(e), kind="err")
            self.events_q.push("term_done", code=code)
            self.events_q.push("files_changed")
        threading.Thread(target=run, daemon=True).start()
        return {"ok": True}

    def terminal_stop(self) -> dict:
        import subprocess
        p = getattr(self, "_proc", None)
        if p is not None and p.poll() is None:
            try:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, timeout=5)
            except Exception:
                p.kill()
        return {"ok": True}


def _img_data_url(img) -> str:
    if img is None:
        return ""
    import base64
    import io
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=82)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
