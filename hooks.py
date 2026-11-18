"""Hooks: your own scripts run at points in an agent run and can block or add context
(milestone 3 of replica/architecture.md).

Config, in any settings scope (user %APPDATA%\\TandemAI\\settings.json, project .tandem/settings.json,
project-local .tandem/settings.local.json); all scopes add up:

    {"hooks": {"PreToolUse": [{"matcher": "run_command|edit_file", "if": "Bash(rm *)",
                               "hooks": [{"type": "command", "command": "python .tandem/hooks/guard.py",
                                          "timeout": 30, "onFailure": "block"}]}]}}

Events: SessionStart, UserPromptSubmit, PreToolUse, PostToolUse, StepDone, Stop.
`matcher` (tool events): a tool name, a list "a|b", or a regex; empty/"*" = all. `if`: one permission rule
(permissions.py syntax) that must also match the call.

The contract with the script:
  stdin   one JSON object: {event, session_id, cwd, goal, tool, tool_input, tool_result, step_id, step_title}
  exit 0  continue; stdout may be JSON {"context": "...", "decision": "block", "reason": "..."} or plain text,
          which is added as context on SessionStart / UserPromptSubmit / PostToolUse / StepDone
  exit 2  block (PreToolUse: the call does not run; UserPromptSubmit: the run does not start; StepDone: the step
          fails); stderr is the reason, given to the model or shown to you
  other   a warning only; the run continues
  timeout a warning, never a hang: the whole process tree is killed. "onFailure": "block" makes a crash,
          timeout or bad output block instead (fail closed).
Project hooks are code from the folder: they run only after you trust that folder once."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "StepDone", "Stop")
BLOCKING = {"UserPromptSubmit", "PreToolUse", "StepDone"}
TOOL_EVENTS = {"PreToolUse", "PostToolUse"}
DEFAULT_TIMEOUT = 60
MAX_TIMEOUT = 600
MAX_OUT = 10_000
WIN = sys.platform == "win32"
_session_trust: Dict[str, bool] = {}
_lock = threading.Lock()


@dataclass
class Outcome:
    blocked: bool = False
    reason: str = ""
    context: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    ran: int = 0

    def context_text(self) -> str:
        return "\n".join(c for c in self.context if c.strip())


# ── config ───────────────────────────────────────────────────────────────────────────────────────────────────────
def _scope_hooks(ws: Optional[str]) -> List[tuple]:
    """[(scope, event, group)] from every scope."""
    import permissions
    import settings
    out = []
    user = settings.get().data.get("hooks") or {}
    out += [("user", ev, g) for ev, groups in user.items() if isinstance(groups, list) for g in groups]
    if ws:
        for scope in ("project", "local"):
            f = permissions._scope_file(ws, scope)
            data = permissions._read_json(f) if f else {}
            hk = data.get("hooks") or {}
            out += [(scope, ev, g) for ev, groups in hk.items() if isinstance(groups, list) for g in groups]
    return [(s, e, g) for s, e, g in out if e in EVENTS and isinstance(g, dict)]


def configured(ws: Optional[str]) -> List[dict]:
    """Flat list for Settings: {scope, event, matcher, if, command, timeout, onFailure}."""
    rows = []
    for scope, ev, g in _scope_hooks(ws):
        for h in g.get("hooks") or []:
            if isinstance(h, dict) and h.get("command"):
                rows.append({"scope": scope, "event": ev, "matcher": g.get("matcher") or "*", "if": g.get("if") or "",
                             "command": str(h["command"]), "timeout": _timeout(h),
                             "onFailure": h.get("onFailure") or "continue"})
    return rows


def _timeout(h: dict) -> int:
    try:
        return max(1, min(MAX_TIMEOUT, int(h.get("timeout") or DEFAULT_TIMEOUT)))
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT


# ── trust (project hooks are code from the folder) ──────────────────────────────────────────────────────────────
def _norm(ws: str) -> str:
    return os.path.normcase(os.path.abspath(ws))


def is_trusted(ws: str) -> bool:
    import settings
    return _norm(ws) in (settings.get().data.get("trusted_folders") or []) or _session_trust.get(_norm(ws), False)


def set_trusted(ws: str, trusted: bool, remember: bool = True) -> None:
    import settings
    _session_trust[_norm(ws)] = trusted
    if remember and trusted:
        S = settings.get()
        with S._lock:
            lst = S.data.setdefault("trusted_folders", [])
            if _norm(ws) not in lst:
                lst.append(_norm(ws))
            S.save()


def _project_hooks_allowed(ws: str, ask: Optional[Callable]) -> bool:
    """Asks once per folder (remembered) before running hooks written into the project's own files."""
    key = _norm(ws)
    if is_trusted(ws):
        return True
    if key in _session_trust:                       # already declined in this session
        return False
    if not callable(ask):
        return False
    cmds = sorted({r["command"] for r in configured(ws) if r["scope"] in ("project", "local")})
    choice = ask("Run this project's hooks?",
                 f"{os.path.basename(ws)} has hooks in its .tandem settings that would run these commands on your "
                 "computer during agent runs:\n\n" + "\n".join(f"- {c}" for c in cmds[:8]) +
                 "\n\nOnly trust folders whose hooks you wrote or checked.",
                 ["Trust this folder", "Don't run them"])
    set_trusted(ws, choice == "Trust this folder")
    return choice == "Trust this folder"


# ── matching ─────────────────────────────────────────────────────────────────────────────────────────────────────
def _matches(group: dict, event: str, tool: str, tool_input: dict, ws: str) -> bool:
    if event not in TOOL_EVENTS:
        return True
    m = str(group.get("matcher") or "").strip()
    if m and m != "*":
        if re.fullmatch(r"[\w\- ,|]+", m):
            names = {x.strip() for x in re.split(r"[|,]", m) if x.strip()}
            import permissions
            aliases = {t for n in names for t in permissions.ALIASES.get(n.lower(), (n,))}
            if tool not in names and tool not in aliases:
                return False
        elif not re.search(m, tool):
            return False
    cond = str(group.get("if") or "").strip()
    if cond:
        import permissions
        return permissions.rule_applies(cond, tool, tool_input or {}, ws)
    return True


# ── running one handler ──────────────────────────────────────────────────────────────────────────────────────────
def _kill_tree(p: subprocess.Popen) -> None:
    try:
        if WIN:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, timeout=10)
        else:
            os.killpg(p.pid, 9)
    except Exception:
        try:
            p.kill()
        except Exception:
            pass


def run_handler(command: str, payload: dict, cwd: str, timeout: int) -> tuple:
    """(exit_code | None on timeout/start failure, stdout, stderr, error)."""
    kw = dict(shell=True, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if WIN:
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        kw["start_new_session"] = True
    env = dict(os.environ, TANDEM_PROJECT_DIR=cwd, TANDEM_HOOK_EVENT=str(payload.get("event", "")))
    try:
        p = subprocess.Popen(command, env=env, **kw)
    except OSError as e:
        return None, "", "", f"could not start: {e}"
    try:
        out, err = p.communicate(json.dumps(payload, default=str).encode("utf-8"), timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(p)
        try:
            p.communicate(timeout=5)
        except Exception:
            pass
        return None, "", "", f"timed out after {timeout}s (stopped)"
    dec = lambda b: (b or b"").decode("utf-8", errors="replace")[:MAX_OUT].strip()  # noqa: E731
    return p.returncode, dec(out), dec(err), ""


# ── the event ────────────────────────────────────────────────────────────────────────────────────────────────────
def fire(event: str, ws: Optional[str], payload: Optional[dict] = None, ask: Optional[Callable] = None,
         log: Callable[[str], None] = lambda s: None) -> Outcome:
    """Run every hook for `event`. Never raises; at worst returns warnings."""
    res = Outcome()
    if event not in EVENTS:
        return res
    try:
        groups = [(s, g) for s, e, g in _scope_hooks(ws) if e == event]
    except Exception as e:                      # a broken settings file must not break a run
        res.warnings.append(f"hooks config unreadable: {e}")
        return res
    if not groups:
        return res
    payload = dict(payload or {}, event=event, cwd=ws or "")
    tool, tool_input = str(payload.get("tool") or ""), payload.get("tool_input") or {}
    project_ok = None
    for scope, g in groups:
        if not _matches(g, event, tool, tool_input, ws or ""):
            continue
        if scope in ("project", "local"):
            if project_ok is None:
                with _lock:
                    project_ok = _project_hooks_allowed(ws, ask)
            if not project_ok:
                continue
        for h in g.get("hooks") or []:
            if not isinstance(h, dict) or (h.get("type") or "command") != "command" or not h.get("command"):
                continue
            cmd, t = str(h["command"]), _timeout(h)
            fail_closed = str(h.get("onFailure") or "").lower() == "block"
            code, out, err, error = run_handler(cmd, payload, ws or os.getcwd(), t)
            res.ran += 1
            label = f"{event} hook `{cmd[:60]}`"
            data = {}
            if out.startswith("{"):
                try:
                    data = json.loads(out)
                except ValueError:
                    data = {}
            if code == 0 and isinstance(data, dict) and data.get("decision") == "block" and event in BLOCKING:
                code, err = 2, str(data.get("reason") or err or "blocked by a hook")
            if code == 2:
                if event in BLOCKING:
                    res.blocked = True
                    res.reason = (res.reason + "\n" if res.reason else "") + (err or f"{label} blocked this")
                    log(f"⛔ {label} blocked: {(err or '')[:200]}")
                    return res                      # first block wins; later hooks do not run
                res.context.append(err)             # non-blocking events: stderr goes back as feedback
                continue
            if code == 0:
                ctx = (data.get("context") or data.get("additionalContext")) if isinstance(data, dict) and data \
                    else (out if not out.startswith("{") else "")
                if ctx:
                    res.context.append(str(ctx)[:MAX_OUT])
                continue
            why = error or f"exited {code}" + (f": {err[:200]}" if err else "")
            if fail_closed and event in BLOCKING:
                res.blocked, res.reason = True, f"{label} failed ({why}) and is set to block on failure"
                log(f"⛔ {res.reason}")
                return res
            res.warnings.append(f"{label} {why}")
            log(f"⚠ {label} {why} (ignored; the run continues)")
    return res
