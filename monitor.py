"""Model Monitor event bus.

Every model call and tool call the agent already makes is reported here as it happens: the prompt
sent, the reply streaming back token by token, tool calls, retries, errors, hand-offs between the
Planner and the Coder. The UI drains the queue at about 15 fps; nothing here calls a model.

Events are redacted (API keys masked) before they are stored, queued or written to the session
log (%APPDATA%\\TandemAI\\logs\\session-<time>.jsonl).
"""
import collections
import datetime
import json
import queue
import threading
import time

import paths
import provider_usage
import redact

ROLES = ("planner", "coder", "reviewer")
MAX_PER_ROLE = 500            # events kept in memory per role (the log file keeps everything)
MAX_TEXT = 200_000            # characters of any one text field
LOG_DIR = paths.SETTINGS_DIR / "logs"


def estimate_tokens(text: str) -> int:
    return max(0, (len(text or "") + 3) // 4)


class MonitorBus:
    def __init__(self):
        self._lock = threading.Lock()
        self.q = queue.SimpleQueue()
        self.history = {r: collections.deque(maxlen=MAX_PER_ROLE) for r in ROLES}
        self.state = {r: "idle" for r in ROLES}
        self.step = {"id": "", "title": "", "kind": ""}
        self.log_path = None
        self._fh = None
        self._calls = 0
        self.tokens_by_role = {}
        self._call_provider = {}      # call id -> provider, until the call ends

    # -- session log ----------------------------------------------------------------
    def open_session(self):
        """Start a fresh session log file. Safe to call once per app launch."""
        with self._lock:
            if self._fh is not None:
                return self.log_path
            try:
                LOG_DIR.mkdir(parents=True, exist_ok=True)
                stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
                self.log_path = LOG_DIR / f"session-{stamp}.jsonl"
                self._fh = open(self.log_path, "a", encoding="utf-8")
            except OSError:
                self._fh = None
            return self.log_path

    def close(self):
        with self._lock:
            if self._fh:
                try:
                    self._fh.close()
                except OSError:
                    pass
                self._fh = None

    def read_log(self, role=None, path=None):
        """All events from the session log (optionally one role's, plus role-less ones)."""
        p = path or self.log_path
        out = []
        if not p:
            return out
        try:
            with open(p, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        continue
                    if role is None or ev.get("role") in (role, ""):
                        out.append(ev)
        except OSError:
            pass
        return out

    # -- core -------------------------------------------------------------------------
    @staticmethod
    def _clean(v):
        if isinstance(v, str):
            v = redact.redact(v)
            return v if len(v) <= MAX_TEXT else v[:MAX_TEXT] + f"\n... [{len(v) - MAX_TEXT} more characters]"
        if isinstance(v, dict):
            return {k: MonitorBus._clean(x) for k, x in v.items()}
        if isinstance(v, (list, tuple)):
            return [MonitorBus._clean(x) for x in v]
        return v

    def emit(self, type_, role="", **kw):
        ev = {"t": time.time(), "type": type_, "role": role,
              "step_id": self.step["id"], "step": self.step["title"]}
        ev.update(self._clean(kw))
        with self._lock:
            if type_ != "chunk":
                if role in self.history:
                    self.history[role].append(ev)
                elif not role:                                  # role-less (step/handoff): both columns
                    for r in ROLES:
                        self.history[r].append(ev)
                if self._fh is not None:
                    try:
                        self._fh.write(json.dumps(ev, ensure_ascii=False) + "\n")
                        self._fh.flush()
                    except (OSError, ValueError):
                        pass
        self.q.put(ev)
        return ev

    def _set_state(self, role, state):
        if role in self.state and self.state[role] != state:
            self.state[role] = state
            self.emit("state", role, state=state)

    # -- steps and hand-offs ------------------------------------------------------------
    def agent_step(self, role, agent, title):
        """A step header for one agent in a multi-agent run (does not touch the global step)."""
        self.emit("step", role, kind="agent", step_id=agent, step=title)

    def set_step(self, step_id, title, kind="step"):
        self.step = {"id": str(step_id), "title": str(title), "kind": kind}
        self.emit("step", "", kind=kind)

    def handoff(self, frm, to, step_id, title):
        self.emit("handoff", "", frm=frm, to=to, handoff_step=str(step_id), handoff_title=str(title))

    def escalation(self, frm, to, reason):
        self.emit("escalation", "", frm=frm, to=to, reason=str(reason))

    # -- model calls -----------------------------------------------------------------------
    def start_call(self, role, provider, model, prompt, attempt=1, fallback=False, agent=""):
        with self._lock:
            self._calls += 1
            cid = self._calls
            self._call_provider[cid] = provider
        self.emit("call_start", role, call_id=cid, provider=provider, model=model, prompt=prompt,
                  chars=len(prompt or ""), tokens_est=estimate_tokens(prompt), attempt=attempt,
                  fallback=bool(fallback), agent=agent)
        self._set_state(role, "thinking")
        return cid

    def chunk(self, call_id, role, text="", thinking=""):
        if text or thinking:
            self._set_state(role, "streaming")
            self.q.put({"t": time.time(), "type": "chunk", "role": role, "call_id": call_id,
                        "text": self._clean(text), "thinking": self._clean(thinking)})

    def end_call(self, call_id, role, ok, text="", thinking="", tokens_in=0, tokens_out=0,
                 ttft_ms=None, total_ms=0, error="", estimated=False, done_reason="", count=True, **extra):
        """count=False: the tokens are shown on the card but already counted elsewhere (a Claude Code turn
        reports the same usage the proxy measured upstream - counting both would double it)."""
        with self._lock:
            provider = self._call_provider.pop(call_id, "")
        if count:
            self.add_tokens(role, int(tokens_in or 0) + int(tokens_out or 0))
            provider_usage.record(provider, bool(ok), tokens_in, tokens_out, estimated)
        self.emit("call_end", role, call_id=call_id, ok=bool(ok), text=text, thinking=thinking,
                  tokens_in=int(tokens_in or 0), tokens_out=int(tokens_out or 0), ttft_ms=ttft_ms,
                  total_ms=int(total_ms or 0), error=error, estimated=bool(estimated),
                  done_reason=done_reason or "", counted=bool(count), **extra)
        self._set_state(role, "idle")

    def add_tokens(self, role, n):
        with self._lock:
            self.tokens_by_role[role] = self.tokens_by_role.get(role, 0) + int(n or 0)

    def parse(self, role, outcome, mode="", how="", path="", raw="", retry=""):
        """How a Coder reply was understood: block | fence-salvaged | json | raw | degenerate | truncated."""
        self.emit("parse", role, outcome=outcome, mode=mode, how=how, path=path, retry=retry, raw=(raw or "")[:6000])

    def guard(self, role, kind, path="", reason=""):
        """A bad write / truncated reply was blocked (kind: rejected | truncated | empty | restored | escalated)."""
        self.emit("guard", role, kind=kind, path=path, reason=reason)

    def retry(self, role, attempt, of, kind, status, message, delay):
        self.emit("retry", role, attempt=attempt, of=of, kind=kind, status=status, message=message,
                  delay=round(delay, 1))

    def error(self, role, kind, status, message, attempt=1):
        self.emit("error", role, kind=kind, status=status, message=message, attempt=attempt)

    def fallback(self, role, frm, to, free=False):
        """free=True: a free model was gone (404) and another free one took over by itself; the page says so."""
        self.emit("fallback", role, frm=frm, to=to, free=bool(free))

    # -- tools -----------------------------------------------------------------------------------
    def tool_start(self, role, name, args, raw="", **extra):
        self.emit("tool_start", role, name=name, args=args, raw=raw, **extra)
        self._set_state(role, "tool")

    def tool_call(self, role, name, args, result, duration_ms, ok, raw="", **extra):
        self.emit("tool_call", role, name=name, args=args, result=result, raw=raw,
                  duration_ms=int(duration_ms), ok=bool(ok), **extra)
        self._set_state(role, "idle")


bus = MonitorBus()
