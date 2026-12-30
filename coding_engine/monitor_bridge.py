"""Claude Code stream-json events (and the proxy's request log) -> Tandem's Model Monitor (monitor.bus).

Three sources, kept apart with a `source` field on every event:
  claude_code   what the CLI did: session start, each assistant turn (streamed), tool calls with their
                results, permission decisions, the final result
  proxy         each HTTP request the CLI made to 127.0.0.1:8082: status, time to first token, duration
  upstream      what the model server reported doing: model, input/output tokens, reasoning

Tokens are counted ONCE, from the upstream usage the proxy recorded. The CLI's own per-turn usage is the
same numbers relayed back, so turn cards show it with count=False. When the upstream reports no usage
nothing is counted or invented; the card says "not reported".

Everything runs on the reader thread; bus.emit is thread-safe and the UI drains it on its own timer.
"""
from __future__ import annotations

import json
import threading
import time
from typing import Dict, Optional

import provider_usage
from monitor import bus

ROLE = "coder"          # Claude Code is the coding engine: its activity lands in the Coder column
MAX_RESULT = 4000


def _short(v, n=300) -> str:
    s = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, default=str)
    return s if len(s) <= n else s[:n] + "…"


def _tool_result_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for b in content:
            if isinstance(b, dict) and b.get("type") == "text":
                out.append(b.get("text") or "")
            elif isinstance(b, dict) and b.get("type") == "image":
                out.append("[image]")
        return "\n".join(out)
    return "" if content is None else str(content)


class MonitorBridge:
    def __init__(self, task_id: str, ui=None, on_activity=None, cloud: bool = False,
                 provider: str = ""):
        self.task_id = task_id
        self.ui = ui
        self.wait = ("waiting", "waiting for the model") if cloud else ("loading", "loading model to GPU memory")
        if cloud and provider == "freepi":        # nothing arrives until the whole reply is ready: say so, it is not stuck
            self.wait = ("waiting", "Freepi sends each reply in one piece; a long file can take 1-4 minutes")
        self.agents: Dict[str, dict] = {}          # tool_use_id -> a subagent (see _agent_*)
        self.on_activity = on_activity or (lambda kind, detail="": None)
        self.session_id = ""
        self.model = ""
        self.turns = 0
        self.shells: set = set()                 # background commands still running
        self.shells_seen = False
        self._call: Optional[dict] = None          # the assistant turn being streamed
        self._tools: Dict[str, dict] = {}          # tool_use_id -> {name, input, t0, kind}
        self._partial = False                      # saw stream_event: turns are built from it
        self.result: Optional[dict] = None
        self.malformed = 0
        self._switched = None       # (from, to) of the last free-model switch shown
        self.lost_writes = 0        # Write/Edit calls cut off by the output cap since the last one that landed
        self.tool_counts: Dict[str, int] = {}
        self.files_touched: Dict[str, str] = {}    # path -> created | edited
        self._live: Dict[str, dict] = {}           # code cards still being written: key -> {tool, path, n}
        self._ended = set()                        # their keys once finished: the proxy is polled, so the last
        self._early = []                           # pieces can come in after the CLI already ran the call
        self._code_lock = threading.RLock()        # the CLI reader and the proxy poller both get here
        self.errors = []
        self.upstream_tokens = {"input": 0, "output": 0, "requests": 0, "unreported": 0}

    # ── entry point ──────────────────────────────────────────────────────────────────────────────
    def handle(self, ev: dict) -> None:
        t = ev.get("type")
        try:
            if t == "stream_event":
                self._partial = True
                self._stream(ev.get("event") or {})
            elif t == "system":
                self._system(ev)
            elif t == "assistant":
                self._assistant(ev)
            elif t == "user":
                self._user(ev)
            elif t == "result":
                self._result(ev)
            elif t == "_malformed":
                self.malformed += 1
                bus.emit("cc_malformed", ROLE, source="claude_code", raw=_short(ev.get("raw"), 400),
                         error=ev.get("error", ""))
        except Exception as e:                       # a translation bug must never kill the stream
            bus.emit("cc_malformed", ROLE, source="claude_code", raw=_short(ev, 400), error=f"monitor: {e}")

    # ── system ───────────────────────────────────────────────────────────────────────────────────
    def _system(self, ev: dict) -> None:
        sub = ev.get("subtype")
        if sub == "init":
            self.session_id = ev.get("session_id") or self.session_id
            self.model = ev.get("model") or self.model
            bus.agent_step(ROLE, "claude_code", f"Claude Code session {self.session_id[:8]}")
            bus.emit("cc_session", ROLE, source="claude_code", phase="started", session_id=self.session_id,
                     model=self.model, cwd=ev.get("cwd", ""), tools=ev.get("tools") or [],
                     version=ev.get("claude_code_version", ""), permission_mode=ev.get("permissionMode", ""),
                     api_key_source=ev.get("apiKeySource", ""), task_id=self.task_id)
            self.on_activity("session", self.session_id)
        elif sub == "permission_denied":
            bus.guard(ROLE, "denied", ev.get("tool_name", ""), _short(ev.get("message", ""), 400))
        elif sub in ("compact_boundary",):
            bus.emit("cc_note", ROLE, source="claude_code", text="Claude Code compacted the conversation "
                                                                 "(the context window was filling up)")
        elif sub in ("api_retry", "api_error"):
            bus.retry(ROLE, ev.get("attempt", 1), ev.get("max_retries", 0) or 0, "api", ev.get("status") or 0,
                      _short(ev.get("error") or ev.get("message") or "", 300), float(ev.get("retry_delay_ms") or 0) / 1000)
        elif sub in ("task_started", "task_progress", "task_updated", "task_notification"):
            self._agent_event(sub, ev)
        # status / ui_invalidate / post_turn_summary: no monitor value

    # ── subagents ────────────────────────────────────────────────────────────────────────────────
    AGENT_TOOLS = ("Agent", "Task")
    AGENT_END = {"completed": "done", "failed": "failed", "killed": "stopped", "stopped": "stopped", "cancelled": "stopped"}

    def agents_running(self) -> int:
        """Subagents still at work in the background: the main agent's turn can end while they write files."""
        return sum(1 for a in self.agents.values() if a["status"] == "running" and a["background"])

    def _agent_new(self, tid: str, inp: dict) -> dict:
        a = self.agents.get(tid)
        if a is None:
            a = self.agents[tid] = {"id": tid, "task": "", "name": str(inp.get("subagent_type") or "general-purpose"),
                                    "title": _short(str(inp.get("description") or ""), 120), "status": "running",
                                    "action": "starting", "steps": [], "tools": 0, "tokens": 0, "files": [],
                                    "summary": "", "t0": time.time(), "seconds": 0, "background": False}
            self._agent_show(a, "started")
        return a

    def _agent_show(self, a: dict, phase: str = "") -> None:
        a["seconds"] = round(time.time() - a["t0"], 1)
        self._ui("engine_agent", **{k: a[k] for k in ("id", "name", "title", "status", "action", "tools", "tokens", "seconds",
                                                      "summary")}, steps=a["steps"][-40:], files=len(a["files"]))
        if phase:
            bus.emit("cc_agent", ROLE, source="claude_code", phase=phase, agent=a["name"], title=a["title"],
                     status=a["status"], tool_uses=a["tools"], tokens=a["tokens"], seconds=a["seconds"],
                     summary=_short(a["summary"], 600))

    def _agent_end(self, a: dict, status: str, summary: str = "") -> None:
        if a["status"] != "running":
            return
        a.update(status=status, summary=_short(summary.strip(), 1500), action="")
        self._agent_show(a, "ended")

    def _agent_event(self, sub: str, ev: dict) -> None:
        tid = ev.get("tool_use_id") or next((k for k, a in self.agents.items() if a["task"] and a["task"] == ev.get("task_id")), "")
        if sub == "task_started":
            if ev.get("task_type") == "local_bash" and ev.get("task_id"):
                self.shells.add(ev["task_id"])
                self.shells_seen = True
            if ev.get("task_type") != "local_agent" or not tid:
                return                                       # a background command is not an agent
            a = self._agent_new(tid, ev)
            a["task"], a["background"] = str(ev.get("task_id") or ""), bool(ev.get("is_backgrounded"))
            return
        if sub == "task_notification":
            self.shells.discard(ev.get("task_id"))
        a = self.agents.get(tid)
        if a is None:
            return
        u = ev.get("usage") or {}
        a["tokens"] = max(a["tokens"], int(u.get("total_tokens") or 0))
        a["tools"] = max(a["tools"], int(u.get("tool_uses") or 0))
        status = str(ev.get("status") or (ev.get("patch") or {}).get("status") or "")
        if sub == "task_notification" and status in self.AGENT_END:
            self._agent_end(a, self.AGENT_END[status], str(ev.get("summary") or ""))
        elif sub == "task_updated" and self.AGENT_END.get(status) in ("failed", "stopped"):
            self._agent_end(a, self.AGENT_END[status], str((ev.get("patch") or {}).get("error") or ""))
        elif a["status"] == "running":
            self._agent_show(a)

    def _agent_step(self, tid: str, name: str, kind: str, what: str) -> None:
        a = self._agent_new(tid, {})
        what = self._rel(what) if kind.startswith("file") else _short(what, 100)
        a["action"] = f"{self.STEP_LABEL.get(kind, name)}: {what}" if what else name
        a["steps"].append(a["action"])
        a["tools"] = max(a["tools"], len(a["steps"]))
        if kind in ("file_write", "file_edit") and what not in a["files"]:
            a["files"].append(what)
        self._agent_show(a)

    # ── streamed turns (--include-partial-messages) ──────────────────────────────────────────────────────
    def _stream(self, e: dict) -> None:
        et = e.get("type")
        if et == "message_start":
            self._close_call(ok=False, error="a new turn began before the previous one ended")
            self.turns += 1
            m = e.get("message") or {}
            cid = bus.start_call(ROLE, "Claude Code CLI", m.get("model") or self.model,
                                 f"Claude Code turn {self.turns} (session {self.session_id[:8]}). The CLI assembles "
                                 f"this prompt itself; the full text is in its session transcript.",
                                 agent="claude_code")
            self._call = {"cid": cid, "t0": time.time(), "ttft": None, "text": "", "thinking": "",
                          "usage": {}, "stop": ""}
            self.on_activity("turn", str(self.turns))
            self._ui("engine_activity", self.wait[0], f"turn {self.turns} · {self.wait[1]}")
        elif et == "content_block_delta" and self._call:
            d = e.get("delta") or {}
            if self._call["ttft"] is None and d.get("type") in ("text_delta", "thinking_delta", "input_json_delta"):
                self._call["ttft"] = int((time.time() - self._call["t0"]) * 1000)
            if d.get("type") == "text_delta":
                if not self._call["text"]:
                    self._ui("engine_activity", "writing", f"turn {self.turns}")
                self._call["text"] += d.get("text") or ""
                bus.chunk(self._call["cid"], ROLE, text=d.get("text") or "")
                self._ui("engine_stream", self.turns, d.get("text") or "")
            elif d.get("type") == "thinking_delta":
                self._call["thinking"] += d.get("thinking") or ""
                bus.chunk(self._call["cid"], ROLE, thinking=d.get("thinking") or "")
        elif et == "message_delta" and self._call:
            self._call["usage"] = e.get("usage") or {}
            self._call["stop"] = (e.get("delta") or {}).get("stop_reason") or ""
        elif et == "message_stop":
            self._close_call(ok=True)

    def _close_call(self, ok: bool, error: str = "") -> None:
        c, self._call = self._call, None
        if not c:
            return
        if self._partial and c["text"]:
            self._ui("engine_stream_end", self.turns)
        elif c["text"].strip():
            self._ui("engine_note", c["text"].strip())
        u = c["usage"] or {}
        bus.end_call(c["cid"], ROLE, ok, text=c["text"], thinking=c["thinking"],
                     tokens_in=int(u.get("input_tokens") or 0), tokens_out=int(u.get("output_tokens") or 0),
                     ttft_ms=c["ttft"], total_ms=int((time.time() - c["t0"]) * 1000), error=error,
                     done_reason=c["stop"], count=False, source="claude_code",
                     usage_note="relayed by the CLI; counted once from the upstream (proxy) usage")

    # ── complete messages ────────────────────────────────────────────────────────────────────────────
    def _assistant(self, ev: dict) -> None:
        m = ev.get("message") or {}
        if ev.get("session_id"):
            self.session_id = ev["session_id"]
        for b in m.get("content") or []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use":
                self._tool_start(b, ev.get("parent_tool_use_id"))
            elif b.get("type") == "text" and not self._partial and b.get("text"):
                # no partial messages: show the finished text as one turn
                self.turns += 1
                cid = bus.start_call(ROLE, "Claude Code CLI", m.get("model") or self.model,
                                     f"Claude Code turn {self.turns}", agent="claude_code")
                bus.end_call(cid, ROLE, True, text=b["text"], count=False, source="claude_code")

    def _tool_start(self, b: dict, parent: Optional[str]) -> None:
        from .policy import category
        name, inp = b.get("name") or "?", b.get("input") or {}
        kind = category(name)
        self._tools[b.get("id") or ""] = {"name": name, "input": inp, "t0": time.time(), "kind": kind, "parent": parent}
        self.tool_counts[name] = self.tool_counts.get(name, 0) + 1
        bus.tool_start(ROLE, name, inp, raw=_short(inp, 2000), source="claude_code", kind=kind,
                       tool_use_id=b.get("id"), subagent=bool(parent),
                       agent=self.agents[parent]["name"] if parent in self.agents else "")
        what = inp.get("file_path") or inp.get("path") or inp.get("command") or inp.get("pattern") or ""
        if self.ui is not None:
            self.ui.log_tool_call(f"claude_code:{name}", _short(what, 200))
        self.on_activity("tool", f"{name} {_short(what, 80)}")
        if kind in ("file_write", "file_edit"):
            with self._code_lock:
                self._code_done(name, inp, b.get("id") or "")
        # an agent and what it does live on its own card: two agents' steps in one list read as one confused agent
        if name in self.AGENT_TOOLS:
            self._agent_new(b.get("id") or "", inp)
        elif parent:
            self._agent_step(parent, name, kind, str(what))
        else:
            self._timeline_step(name, kind, inp, what)

    # ── the code itself, while it is being written ───────────────────────────────────────────────
    def _code(self, key: str, state: str, text: str = "") -> None:
        c = self._live[key]
        self._ui("engine_code", key=key, tool=c["tool"], path=self._rel(c["path"]), text=text, state=state)

    def _code_live(self, ev: dict) -> None:
        """A piece of a file the model is writing (the proxy reports it before the tool call is complete)."""
        key = f"{ev.get('id')}:{ev.get('call', 0)}"
        if key in self._ended:
            return
        if key not in self._live:
            here = (str(ev.get("name") or ""), self._rel(ev.get("path") or ""))
            if here in self._early:
                self._early.remove(here)
                self._ended.add(key)
                return
            if not here[1] and any(n == here[0] for n, _ in self._early):
                return                                      # its path is not in yet: the next report tells
        c = self._live.setdefault(key, {"tool": str(ev.get("name") or ""), "path": "", "n": 0})
        c["path"] = str(ev.get("path") or c["path"])
        text, at = ev.get("code") or "", int(ev.get("code_at") or 0)
        end = at + len(text)
        if text and at > c["n"]:
            text = "\n[...]\n" + text                      # a report was missed; the finished call has it all
        elif at < c["n"]:
            text = text[c["n"] - at:]                      # read twice (the poll and the last look at the end)
        c["n"] = max(c["n"], end)
        self._code(key, "live", text)

    def _code_done(self, name: str, inp: dict, tool_id: str) -> None:
        """The complete tool call arrived: its text replaces what was streamed."""
        path = str(inp.get("file_path") or inp.get("notebook_path") or "")
        same = [k for k, c in self._live.items() if c["tool"] == name]
        key = next((k for k in same if self._rel(self._live[k]["path"]) == self._rel(path)), None)
        if key is None:                                     # nothing was streamed for it: show it whole
            key = tool_id or f"tool:{self.steps_seen()}"
            self._early.append((name, self._rel(path)))
        self._live[key] = {"tool": name, "path": path, "n": 0}
        edits = inp.get("edits") if isinstance(inp.get("edits"), list) else []
        text = inp.get("content") or inp.get("new_string") or inp.get("new_source") or \
            "\n\n".join(str(e.get("new_string") or "") for e in edits if isinstance(e, dict))
        self._code(key, "done", str(text or ""))
        del self._live[key]
        self._ended.add(key)

    def _code_cut(self, request_id: str = "", names=None) -> None:
        """Calls that never became complete (token limit, a dropped connection): say so on their cards."""
        left = list(names) if names is not None else None
        for key in reversed(list(self._live)):
            if request_id and not key.startswith(f"{request_id}:"):
                continue
            if left is not None:
                if self._live[key]["tool"] not in left:
                    continue
                left.remove(self._live[key]["tool"])
            self._code(key, "cut")
            del self._live[key]
            self._ended.add(key)

    def steps_seen(self) -> int:
        return sum(self.tool_counts.values())

    def _user(self, ev: dict) -> None:
        m = ev.get("message") or {}
        content = m.get("content")
        if not isinstance(content, list):
            return
        for b in content:
            if not isinstance(b, dict) or b.get("type") != "tool_result":
                continue
            tid = b.get("tool_use_id") or ""
            info = self._tools.pop(tid, None) or {"name": "?", "input": {}, "t0": time.time(), "kind": "other"}
            ok = not b.get("is_error")
            text = _tool_result_text(b.get("content"))
            bus.tool_call(ROLE, info["name"], info["input"], _short(text, MAX_RESULT),
                          (time.time() - info["t0"]) * 1000, ok, raw=_short(info["input"], 2000),
                          source="claude_code", kind=info["kind"], tool_use_id=tid)
            if ok and info["kind"] in ("file_write", "file_edit"):
                p = info["input"].get("file_path") or info["input"].get("notebook_path") or ""
                if p:
                    self.files_touched[p] = "written" if info["kind"] == "file_write" else "edited"
            if info["name"] in self.AGENT_TOOLS:
                a = self.agents.get(tid)
                if a and (not a["background"] or not ok):    # it ran inside the turn: this is its answer
                    self._agent_end(a, "done" if ok else "failed", text)
            elif not info.get("parent"):
                self._timeline_result(ok, text)
            self.on_activity("tool_done", info["name"])

    def _result(self, ev: dict) -> None:
        self._close_call(ok=not ev.get("is_error"), error="" if not ev.get("is_error") else "the turn ended with an error")
        self.result = ev
        u = ev.get("usage") or {}
        bus.emit("cc_result", ROLE, source="claude_code", subtype=ev.get("subtype", ""),
                 is_error=bool(ev.get("is_error")), num_turns=ev.get("num_turns"),
                 duration_ms=ev.get("duration_ms"), duration_api_ms=ev.get("duration_api_ms"),
                 session_id=ev.get("session_id", self.session_id), stop_reason=ev.get("stop_reason"),
                 result=_short(ev.get("result") or "", MAX_RESULT), errors=ev.get("errors") or [],
                 cli_usage={"input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens")},
                 usage_note="the CLI's totals; Tandem counts the upstream usage the proxy measured")

    # ── the Agent view timeline (the UI delegate's existing step / result calls) ─────────────────────
    STEP_LABEL = {"file_read": "Read", "file_write": "Write", "file_edit": "Edit", "search": "Search",
                  "command": "Run a command", "task": "Plan", "other": "Tool"}

    def _ui(self, method, *a, **kw):
        fn = getattr(self.ui, method, None) if self.ui is not None else None
        if callable(fn):
            try:
                fn(*a, **kw)
            except Exception:
                pass

    PHASE = {"file_read": "reading", "search": "reading", "file_write": "coding", "file_edit": "coding",
             "command": "running"}

    def _timeline_step(self, name, kind, inp, what):
        self.steps = getattr(self, "steps", 0) + 1
        self._ui("engine_activity", self.PHASE.get(kind, "working"), f"{name} {_short(what, 90)}".strip())
        path = inp.get("file_path") or inp.get("notebook_path") or inp.get("path") or ""
        detail = inp.get("command") or inp.get("content") or inp.get("new_string") or inp.get("pattern") or ""
        self._ui("log_ai_step", self.steps, 0, json.dumps({"tool": name, "path": str(path),
                                                           "command": str(detail)[:1500]}),
                 preamble=f"{self.STEP_LABEL.get(kind, 'Tool')}: {_short(what, 90)}" if what else name)

    def _timeline_result(self, ok, text):
        self._ui("engine_activity", "thinking", "reading the result")
        self._ui("log_ai_result", ok, _short(text, 600) if not ok else _short(text, 150))

    # ── outside the stream ───────────────────────────────────────────────────────────────────────────
    def permission(self, tool: str, decision: str, reason: str, stage: str) -> None:
        bus.emit("cc_permission", ROLE, source="claude_code", tool=tool, decision=decision, reason=_short(reason, 400),
                 stage=stage)

    def stderr(self, line: str) -> None:
        if "unrecognized_model" in line:
            return          # the CLI notes a non-Anthropic model name; expected with a local model
        bus.emit("cc_stderr", ROLE, source="claude_code", text=_short(line, 1000))

    def _rel(self, path: str) -> str:
        """A path as the user knows it: relative to the workspace, forward slashes."""
        p = str(path or "").replace("\\", "/")
        ws = str(getattr(self.ui, "current_workspace_path", "") or "").replace("\\", "/").rstrip("/")
        if ws and p.lower().startswith(ws.lower() + "/"):
            return p[len(ws) + 1:]
        parts = [x for x in p.split("/") if x]
        return "/".join(parts[-3:]) if len(parts) > 3 else p

    def progress(self, ev: dict) -> None:
        """Live state of the reply the proxy is still receiving (it buffers tool calls until they are complete,
        so Claude Code itself sees nothing until the whole file has been written)."""
        turn = f"turn {max(1, self.turns)}"
        ph = ev.get("phase")
        if ph == "thinking":
            n = int(ev.get("chars") or 0)
            self._ui("engine_activity", "thinking", f"{turn} · thinking · "
                     + (f"{n / 1000:.1f}k chars" if n >= 1000 else f"{n} chars"))
        elif ph == "text":
            self._ui("engine_activity", "writing", f"{turn} · writing a reply")
        elif ph == "tool":
            name, path = str(ev.get("name") or ""), self._rel(ev.get("path") or "")
            lines = int(ev.get("lines") or 0)
            if name in ("Write", "Edit", "MultiEdit", "NotebookEdit"):
                with self._code_lock:
                    self._code_live(ev)
            if name == "Write":
                detail = f"writing {path or 'a file'}" + (f" · {lines + 1} lines" if lines else "")
                self._ui("engine_activity", "coding", f"{turn} · {detail}")
            elif name in ("Edit", "MultiEdit", "NotebookEdit"):
                self._ui("engine_activity", "coding", f"{turn} · editing {path or 'a file'}")
            elif name == "Bash":
                self._ui("engine_activity", "running", f"{turn} · preparing a command")
            elif name in ("Read", "Grep", "Glob"):
                self._ui("engine_activity", "reading", f"{turn} · {name.lower()} {path}".rstrip())
            else:
                self._ui("engine_activity", "working", f"{turn} · preparing {name or 'a tool call'}")

    def proxy_event(self, ev: dict) -> None:
        kind = ev.get("kind")
        if kind == "progress":
            self.progress(ev)
            return
        if kind == "model_switched":
            frm, to = str(ev.get("switched_from") or ""), str(ev.get("upstream_model") or "")
            if (frm, to) != self._switched:              # the proxy reports every request; say it once
                self._switched = (frm, to)
                bus.fallback(ROLE, frm, to, free=True)
                self._ui("log_terminal", f"Coder: {frm} is down at {ev.get('provider')}; switched to {to} (also free)",
                         tag="info")
            return
        if kind == "request_start":
            self._early.clear()                     # events come in order: nothing late is left to wait for
            # the next model call: from here until its first token the GPU is processing the prompt
            self._ui("engine_activity", self.wait[0], f"turn {max(1, self.turns)} · {self.wait[1]}")
            bus.emit("proxy_request", ROLE, source="proxy", phase="start", request_id=ev.get("id"),
                     upstream_model=ev.get("upstream_model"), provider=ev.get("provider"), stream=ev.get("stream"),
                     n_messages=ev.get("n_messages"), n_tools=ev.get("n_tools"), max_tokens=ev.get("max_tokens"))
            return
        if kind != "request_end":
            return
        status = ev.get("status")
        if status in ("error", "cancelled"):
            self._code_cut(str(ev.get("id")))
        elif ev.get("discarded_tool_calls"):
            self._code_cut(str(ev.get("id")), [str(n) for n in ev["discarded_tool_calls"]])
        bus.emit("proxy_request", ROLE, source="proxy", phase="end", request_id=ev.get("id"), status=status,
                 http_status=ev.get("http_status"), ttft_ms=ev.get("ttft_ms"), duration_ms=ev.get("duration_ms"),
                 error=ev.get("error") or "", stop_reason=ev.get("stop_reason"),
                 tool_calls=ev.get("tool_calls") or [], discarded_tool_calls=ev.get("discarded_tool_calls") or [])
        done = [str(n) for n in (ev.get("tool_calls") or [])]
        lost = [str(n) for n in (ev.get("discarded_tool_calls") or [])]
        if any(n in ("Write", "Edit", "MultiEdit") for n in done):
            self.lost_writes = 0
        self.lost_writes += sum(1 for n in lost if n in ("Write", "Edit", "MultiEdit", "unknown"))
        tin, tout = ev.get("input_tokens"), ev.get("output_tokens")
        reported = bool(ev.get("usage_source"))
        self.upstream_tokens["requests"] += 1
        provider_usage.record(ev.get("provider") or "", status != "error", tin if reported else 0, tout if reported else 0)
        if reported:
            self.upstream_tokens["input"] += int(tin or 0)
            self.upstream_tokens["output"] += int(tout or 0)
            bus.add_tokens(ROLE, int(tin or 0) + int(tout or 0))      # the one place tokens are counted
        else:
            self.upstream_tokens["unreported"] += 1
        bus.emit("upstream_usage", ROLE, source="upstream", request_id=ev.get("id"), model=ev.get("upstream_model"),
                 provider=ev.get("provider"), input_tokens=tin if reported else None,
                 output_tokens=tout if reported else None, usage_source=ev.get("usage_source") or "not reported",
                 reasoning_chars=ev.get("reasoning_chars"), ttft_ms=ev.get("ttft_ms"),
                 duration_ms=ev.get("duration_ms"))
        if status == "error":
            self.errors.append(ev.get("error") or "proxy request failed")
            bus.error(ROLE, "upstream", ev.get("http_status") or 0, ev.get("error") or "proxy request failed")

    def finish(self, ok: bool, reason: str = "") -> None:
        """The process is gone: close what is still open so no card spins forever."""
        self._close_call(ok=False, error=reason or "the Claude Code process ended mid-turn")
        self._code_cut()
        for a in self.agents.values():
            self._agent_end(a, "stopped", "Claude Code ended before this agent reported back")
        for tid, info in list(self._tools.items()):
            bus.tool_call(ROLE, info["name"], info["input"], "(no result: the process ended first)",
                          (time.time() - info["t0"]) * 1000, False, source="claude_code", kind=info["kind"],
                          tool_use_id=tid)
        self._tools.clear()
