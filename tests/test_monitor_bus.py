"""Model Monitor event stream: streamed calls, retries, fallback, redaction, log file, tool /
hand-off / escalation events from the agent loop. No UI. Run: python tests/test_monitor_bus.py"""
import json
import os
import queue
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_core  # noqa: E402
import llm  # noqa: E402
import monitor  # noqa: E402
import secrets_store  # noqa: E402
import settings  # noqa: E402
from monitor import bus  # noqa: E402
from plan import Plan  # noqa: E402

secrets_store.SERVICE = "TandemAI-test"
KEY = "sk-or-v1-SECRETKEY1234567890"
hits = {"n": 0}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        hits["n"] += 1
        if body["model"] == "flaky" and hits["n"] <= 1:
            d = json.dumps({"error": {"message": "slow down"}}).encode()
            self.send_response(429)
            self.send_header("Content-Length", str(len(d)))
            self.end_headers()
            self.wfile.write(d)
            return
        if body["model"] == "dead":
            d = json.dumps({"error": {"message": "payment"}}).encode()
            self.send_response(402)
            self.send_header("Content-Length", str(len(d)))
            self.end_headers()
            self.wfile.write(d)
            return
        sse = (b'data: {"choices":[{"delta":{"content":"Hel"}}]}\n\n'
               b'data: {"choices":[{"delta":{"content":"lo "}}]}\n\n'
               b'data: {"choices":[{"delta":{"content":"world"}}]}\n\n'
               b'data: {"choices":[],"usage":{"prompt_tokens":11,"completion_tokens":3}}\n\n'
               b'data: [DONE]\n\n')
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(sse)))
        self.end_headers()
        self.wfile.write(sse)


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}/v1"
S = settings.get()
S.set_provider("openrouter", enabled=True, base_url=base)
S.set_provider("groq", enabled=True, base_url=base)
secrets_store.set_key("openrouter", KEY)
secrets_store.set_key("groq", "k2")
import redact  # noqa: E402
redact.refresh()


def drain():
    out = []
    while True:
        try:
            out.append(bus.q.get_nowait())
        except queue.Empty:
            return out


try:
    log = bus.open_session()
    assert log and str(log).startswith(str(Path(tmp) / "TandemAI" / "logs")) and log.name.startswith("session-")
    drain()

    # ── 1. a streamed call: start, chunks, end with usage / ttft / speed inputs ────────────
    S.set_role("planner", provider="openrouter", model="m", retries=0, fallback_provider="", fallback_model="")
    bus.set_step("plan", "Plan creation", "planning")
    r = llm.call_role("planner", f"Plan this. My key is {KEY}")
    assert r["response"] == "Hello world" and r["eval_count"] == 3 and r["prompt_eval_count"] == 11, r
    ev = drain()
    types = [e["type"] for e in ev]
    assert types[0] == "step" and "call_start" in types and "call_end" in types, types
    chunks = [e for e in ev if e["type"] == "chunk"]
    assert [c["text"] for c in chunks] == ["Hel", "lo ", "world"], chunks            # token by token
    start = next(e for e in ev if e["type"] == "call_start")
    end = next(e for e in ev if e["type"] == "call_end")
    assert start["role"] == "planner" and start["provider"] == "openrouter" and start["step"] == "Plan creation"
    assert KEY not in start["prompt"] and "REDACTED" in start["prompt"]            # keys masked
    assert end["ok"] and end["text"] == "Hello world" and end["tokens_in"] == 11 and end["tokens_out"] == 3
    assert end["ttft_ms"] is not None and end["total_ms"] >= end["ttft_ms"] and not end["estimated"]
    states = [e["state"] for e in ev if e["type"] == "state"]
    assert states == ["thinking", "streaming", "idle"], states

    # ── 2. 429 then success: error + retry events, then a second call ──────────────────────
    hits["n"] = 0
    llm._backoff_delay = lambda a, e: 0.01
    S.set_role("coder", provider="openrouter", model="flaky", retries=2)
    r = llm.call_role("coder", "write code")
    assert r["response"] == "Hello world"
    ev = drain()
    kinds = [e["type"] for e in ev if e["type"] in ("call_start", "call_end", "error", "retry")]
    assert kinds == ["call_start", "call_end", "error", "retry", "call_start", "call_end"], kinds
    err = next(e for e in ev if e["type"] == "error")
    assert err["status"] == 429 and err["kind"] == "rate_limit" and err["attempt"] == 1
    rt = next(e for e in ev if e["type"] == "retry")
    assert rt["attempt"] == 2 and rt["of"] == 3
    ends = [e for e in ev if e["type"] == "call_end"]
    assert [e["ok"] for e in ends] == [False, True]
    assert [e["attempt"] for e in ev if e["type"] == "call_start"] == [1, 2]

    # ── 3. fallback is reported ───────────────────────────────────────────────────────────────
    S.set_role("coder", provider="openrouter", model="dead", retries=0, fallback_provider="groq",
               fallback_model="ok")
    r = llm.call_role("coder", "x")
    assert r.get("used_fallback")
    ev = drain()
    fb = next(e for e in ev if e["type"] == "fallback")
    assert fb["frm"] == "openrouter/dead" and fb["to"] == "groq/ok"
    assert [e.get("fallback") for e in ev if e["type"] == "call_start"] == [False, True]

    # ── 4. history: chunks are not kept, the cap holds, the log has everything ──────────────────
    assert all(e["type"] != "chunk" for e in bus.history["planner"])
    for i in range(monitor.MAX_PER_ROLE + 50):
        bus.error("reviewer", "x", 500, f"e{i}")
    assert len(bus.history["reviewer"]) == monitor.MAX_PER_ROLE
    drain()
    logged = bus.read_log(role="reviewer")
    assert sum(1 for e in logged if e["type"] == "error") == monitor.MAX_PER_ROLE + 50   # nothing lost on disk
    text = Path(bus.log_path).read_text(encoding="utf-8")
    assert KEY not in text and '"type": "chunk"' not in text

    # ── 5. the agent loop reports steps, tool calls, hand-offs and escalations ───────────────────
    class UI:
        def __init__(self):
            self.current_workspace_path = tempfile.mkdtemp()
            self.session_history, self.current_turns = [], []
            self._stop_requested = False
            self.planner_calls = 0
            self.verify_state, self.plan_brief, self.design_system, self.design_ctx = {}, {}, "", {}

        def log_terminal(self, m, tag="info"): pass
        def log_ai_status(self, *a): pass
        def log_ai_step(self, *a): pass
        def log_ai_result(self, *a): pass
        def log_tool_call(self, *a): pass
        def _show_diff(self, *a): pass
        def refresh_file_tree(self, *a): pass
        def _increment_tokens(self, n): pass
        def show_llm_error(self, d): pass
        def set_running(self, r): pass
        def log_plan_change(self, k, t): pass
        def update_checklist(self, p): pass
        def ask_user(self, t, m, b): return b[-1]

    WRITE = json.dumps({"tool": "write_file", "path": "a.txt", "content": "hello hello hello hello"})
    DONE = json.dumps({"tool": "step_done", "message": "ok"})
    BAD = json.dumps({"tool": "read_file", "path": "nope.txt"})
    ops = lambda *o: json.dumps({"ops": list(o), "note": "n"})
    coder = [WRITE, DONE] + [BAD] * 9
    planner = [ops({"op": "drop_step", "id": "s2", "reason": "cannot"}), ops({"op": "done", "summary": "ok"})]

    def fake(role, prompt, notify=None, stop=None):
        return {"response": (coder if role == "coder" else planner).pop(0), "eval_count": 1}

    agent_core.call_role = fake
    S.data["replan_every_n"] = 99
    plan = Plan.from_data({"complexity": "low", "reasoning": "r", "steps": [
        {"id": "s1", "title": "Write file", "instruction": "w"},
        {"id": "s2", "title": "Impossible step", "instruction": "i", "depends_on": ["s1"]}]})
    drain()
    agent_core.agent_loop(UI(), "g", "Write code", "m", plan, "", "m")
    ev = drain()
    seq = [(e["type"], e.get("name") or e.get("handoff_step") or "") for e in ev
           if e["type"] in ("step", "handoff", "tool_start", "tool_call", "escalation")]
    assert ("handoff", "s1") in seq and ("handoff", "s2") in seq, seq
    tools_ = [e for e in ev if e["type"] == "tool_call"]
    assert tools_[0]["name"] == "write_file" and tools_[0]["ok"] and tools_[0]["duration_ms"] >= 0
    assert "a.txt" in json.dumps(tools_[0]["args"]) and "hello hello" in tools_[0]["raw"]
    assert any(not t["ok"] for t in tools_)                                           # failures flagged
    esc = [e for e in ev if e["type"] == "escalation"]
    assert len(esc) == 1 and esc[0]["frm"] == "coder" and esc[0]["to"] == "planner" and "s2" in esc[0]["reason"]
    steps = [(e["step_id"], e["step"]) for e in ev if e["type"] == "step"]
    assert ("s1", "Write file") in steps and any(s[0] == "review" for s in steps), steps
    # the hand-off to the Coder comes after the step header it belongs to
    i_step = next(i for i, e in enumerate(ev) if e["type"] == "step" and e["step_id"] == "s2")
    i_hand = next(i for i, e in enumerate(ev) if e["type"] == "handoff" and e["handoff_step"] == "s2")
    assert i_step < i_hand
    print("monitor bus tests passed")
finally:
    bus.close()
    secrets_store.delete_key("openrouter")
    secrets_store.delete_key("groq")
