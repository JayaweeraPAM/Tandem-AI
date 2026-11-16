"""Model Monitor: live streams for Planner and Coder at the same time, tool rows, hand-off and
escalation markers, Raw/Pretty, filters, pause, copy, log reload, tab dot, step jump, redaction.
Slow-streaming mock Planner (OpenAI-style SSE) and Coder (Ollama NDJSON); real UI. Needs a display."""
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

SECRET = "sk-or-v1-TOPSECRET1234567890abcd"
PLAN = {"complexity": "low", "reasoning": "Two small files.", "steps": [
    {"id": "s1", "title": "Write a.txt", "instruction": "write a", "files": ["a.txt"],
     "acceptance_check": "exists", "depends_on": []},
    {"id": "s2", "title": "Write b.txt", "instruction": "write b", "files": ["b.txt"],
     "acceptance_check": "exists", "depends_on": ["s1"]}]}
seen = {"coder": 0, "planner": 0}


def pieces(text, n):
    k = max(1, len(text) // n)
    return [text[i:i + k] for i in range(0, len(text), k)]


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        d = json.dumps({"data": [{"id": "m"}], "models": [{"name": "qwen2.5-coder:14b"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(d)))
        self.end_headers()
        self.wfile.write(d)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        if self.path.endswith("/api/chat"):                                   # coder: Ollama NDJSON
            seen["coder"] += 1
            n = seen["coder"]
            text = (json.dumps({"tool": "write_file", "path": f"f{(n + 1) // 2}.txt", "content": "hello world, hello world, hello"})
                    if n % 2 else json.dumps({"tool": "step_done", "message": "done"}))
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.end_headers()
            for p in pieces(text, 6):
                self.wfile.write((json.dumps({"message": {"content": p}, "done": False}) + "\n").encode())
                self.wfile.flush()
                time.sleep(0.12)
            self.wfile.write((json.dumps({"message": {"content": ""}, "done": True,
                                          "prompt_eval_count": 120, "eval_count": 18}) + "\n").encode())
            return
        if not body.get("stream"):                                            # preflight 1-token probe
            d = json.dumps({"choices": [{"message": {"content": "h"}}], "usage": {}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(d)))
            self.end_headers()
            self.wfile.write(d)
            return
        prompt = body["messages"][0]["content"]                               # planner: OpenAI SSE
        seen["planner"] += 1
        if "A run is in progress" in prompt:
            text = json.dumps({"ops": [{"op": "done", "summary": "Both files written"}], "note": "ok"})
        else:
            text = json.dumps(PLAN)
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for p in pieces(text, 10):
            self.wfile.write(("data: " + json.dumps({"choices": [{"delta": {"content": p}}]}) + "\n\n").encode())
            self.wfile.flush()
            time.sleep(0.12)
        self.wfile.write(("data: " + json.dumps({"choices": [], "usage": {"prompt_tokens": 300,
                                                                          "completion_tokens": 40}}) + "\n\n").encode())
        self.wfile.write(b"data: [DONE]\n\n")


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"

import customtkinter as ctk  # noqa: E402
import secrets_store  # noqa: E402
import settings  # noqa: E402

secrets_store.SERVICE = "TandemAI-test"
S = settings.get()
S.set_provider("openrouter", enabled=True, base_url=base + "/v1")
S.set_provider("ollama", base_url=base)
secrets_store.set_key("openrouter", SECRET)
S.set_role("planner", provider="openrouter", model="m", retries=0)
S.set_role("coder", provider="ollama", model="qwen2.5-coder:14b", retries=0)
S.set_ui(run_mode="review")

import agent  # noqa: E402
import redact  # noqa: E402
from monitor import bus  # noqa: E402

redact.refresh()
a = agent.AgentGUI()
a.file_mode_enabled = False                     # this test is about the tool loop in the Model Monitor
res = {"states": {"planner": set(), "coder": set()}, "dot_seen": False}
mm = None


def walk(w):
    yield w
    for c in w.winfo_children():
        yield from walk(c)


def elided(col, tag):
    return str(col.tb.tag_cget(tag, "elide")).lower() in ("1", "true")


def text(role):
    return mm.cols[role].tb.get("1.0", "end")


def sample():
    """Every 80 ms: which states are the two columns in; is the tab dot visible off-tab."""
    for r in ("planner", "coder"):
        res["states"][r].add(mm.cols[r].state)
    if a.center_tabs.get() != "Model Monitor" and getattr(a, "_mm_dot", None) is not None \
            and a._mm_dot.winfo_ismapped():
        res["dot_seen"] = True
    a.after(80, sample)


def start():
    global mm
    mm = a.model_monitor
    a.center_tabs.set("AI Agent Mode")
    a._composer_placeholder_off()
    a.agent_goal_box.insert("1.0", f"write two files (my key is {SECRET})")
    a.start_agent_pipeline()
    sample()


def approve():
    res["review"] = a.plan_section.reviewing
    if a.plan_section.reviewing:
        a.plan_section.approve_btn.invoke()


def mid_run():
    """Open the monitor while the run is going: the Planner column already holds the plan stream."""
    a.center_tabs.set("Model Monitor")
    a.update()
    res["mid_planner_has_plan"] = "complexity" in text("planner")


def checks():
    pl, co = mm.cols["planner"], mm.cols["coder"]
    res["run_done"] = a.ai_status_lbl.cget("text") == "Complete"
    pt, ct = text("planner"), text("coder")
    # both streamed; tool rows; hand-offs; steps
    res["planner_text"] = ("Plan creation" in pt, "complexity" in pt, "Two small files" in pt, "✓" in pt)
    res["coder_tools"] = ("write_file" in ct, "step_done" in ct, "(" in ct and "ms)" in ct)
    res["handoffs"] = ("Planner sent step s1 to Coder: Write a.txt" in ct,
                       "Planner sent step s2 to Coder: Write b.txt" in ct, "Planner sent step s1" in pt)
    res["steps"] = ("Write a.txt" in ct and "Write b.txt" in ct)
    res["states_seen"] = {k: sorted(v) for k, v in res["states"].items()}
    res["tagdbg"] = [t for t in co.tb.tag_names() if t.startswith(("in", "out"))][:8]
    res["events_n"] = len(co.events)
    # input blocks are collapsed (elided) by default and carry a size
    res["collapsed"] = elided(co, "inb3") if "inb3" in co.tb.tag_names() else None
    res["input_hdr"] = "Input" in ct and "chars" in ct and "tok" in ct
    # stats header
    res["stats"] = (pl.stats["in"] > 0 and pl.stats["out"] > 0, co.stats["tps"] is not None, co.stats["ttft"] is not None)
    res["stat_lbl"] = ("tok/s" in co.stat_lbl.cget("text"), "first token" in co.stat_lbl.cget("text"))
    # redaction in everything shown and logged
    res["redacted"] = (SECRET not in pt and SECRET not in ct and SECRET not in pl.transcript_text(),
                       SECRET not in open(bus.log_path, encoding="utf-8").read())
    # Pretty vs Raw
    pretty_has_lang = "json" in pt
    pl.mode_seg.set("Raw")
    pl._on_mode("Raw")
    raw_text = text("planner")
    res["raw_pretty"] = (pretty_has_lang, "json\n" not in raw_text and '"complexity": "low"' in raw_text.replace("  ", " ")
                         or '"complexity":"low"' in raw_text)
    pl.mode_seg.set("Pretty")
    pl._on_mode("Pretty")
    # filters
    co.filter_seg.set("Tools only")
    co._on_filter("Tools only")
    res["filter_tools"] = (elided(co, "cat_output"), not elided(co, "cat_tool"))
    co.filter_seg.set("Errors")
    co._on_filter("Errors")
    res["filter_errors"] = elided(co, "cat_tool") and not elided(co, "cat_error")
    co.filter_seg.set("All")
    co._on_filter("All")
    # expand an input block
    hdr = [t for t in co.tb.tag_names() if t.startswith("inh")][0]
    body = "inb" + hdr[3:]
    before = elided(co, body)
    co._toggle_body(body, hdr)
    res["expand"] = (before, elided(co, body))
    co._toggle_body(body, hdr)
    # escalation marker (what the loop emits when a step fails after its retries)
    bus.escalation("coder", "planner", "step s2 failed after 3 attempts: boom")
    bus.handoff("planner", "coder", "s9", "Extra step")
    time.sleep(0.3)
    a.update()
    res["escalation"] = "Escalation: Coder" in text("coder") and "Escalation: Coder" in text("planner")
    # switching tabs mid-run loses nothing
    snap = text("coder")
    a.center_tabs.set("Terminal")
    a.update()
    a.center_tabs.set("Model Monitor")
    a.update()
    res["tabs_kept"] = text("coder") == snap
    # pause freezes the view only; the events keep coming and nothing is lost
    n0 = len(co.events)
    co.toggle_pause()
    bus.error("coder", "x", 500, "while paused")
    time.sleep(0.3)
    a.update()
    frozen = "while paused" not in text("coder")
    pend = len(co.pending)
    co.toggle_pause()
    a.update()
    res["pause"] = (frozen, pend >= 1, "while paused" in text("coder"), len(co.events) > n0)
    # copy transcript
    co.copy_transcript()
    clip = a.clipboard_get()
    res["copy"] = ("step_done" in clip and "INPUT" in clip and SECRET not in clip)
    # full log reload
    n_mem = len(co.events)
    co.toggle_log()
    res["log_view"] = (co.view_events is not None and len(co.view_events) >= n_mem and "write_file" in text("coder"))
    co.toggle_log()
    res["log_back"] = co.view_events is None
    # click on a step header jumps to the plan pane
    a.center_tabs.set("Model Monitor")
    co._goto_step(("s1", "Write a.txt"))
    a.update()
    res["jump"] = (a.center_tabs.get(), a.plan_section._flash)
    a.center_tabs.set("Model Monitor")
    # column toggles keep their transcript
    mm.vars["planner"].set(False)
    mm.layout_columns()
    a.update()
    hidden = not pl.winfo_ismapped()
    mm.vars["planner"].set(True)
    mm.layout_columns()
    a.update()
    res["toggle"] = (hidden, pl.winfo_ismapped(), "complexity" in text("planner"))
    # Reviewer column only when it is a different model than the Planner
    res["rev_hidden"] = not mm.cols["reviewer"].winfo_ismapped()
    S.set_role("reviewer", use_planner=False, provider="ollama", model="other:7b")
    mm.layout_columns()
    a.update()
    res["rev_shown"] = mm.cols["reviewer"].winfo_ismapped()
    # clear affects the display only
    co.clear()
    res["clear"] = (text("coder").strip() == "", len(bus.read_log(role="coder")) > 5)
    # the message cap holds
    for i in range(520):
        bus.error("coder", "x", 500, f"flood {i}")
    time.sleep(0.5)
    a.update()
    res["cap"] = len(co.events) <= 500 and len(co._marks) <= 500
    a.destroy()


def shot(name):
    from PIL import ImageGrab
    a.attributes("-topmost", True)
    a.focus_force()
    a.update()
    x, y = a.winfo_rootx(), a.winfo_rooty()
    ImageGrab.grab((x, y, x + a.winfo_width(), y + a.winfo_height())).save(os.environ["TANDEM_SHOT"] % name)


if os.environ.get("TANDEM_SHOT"):                        # optional screenshots for a visual check
    a.after(8300, lambda: shot("live"))
    a.after(20600, lambda: shot("final"))
a.after(900, start)
a.after(5200, approve)
a.after(7600, mid_run)
a.after(21000, checks)
a.update()
a.mainloop()
print(res)
assert res["review"] and res["run_done"], res
assert res["mid_planner_has_plan"], res
assert all(res["planner_text"]) and all(res["coder_tools"]), res
assert res["handoffs"] == (True, True, True) and res["steps"], res
assert "streaming" in res["states_seen"]["planner"] and "streaming" in res["states_seen"]["coder"], res
assert res["dot_seen"], res                                              # tab dot while streaming off-tab
assert res["collapsed"] in (True, None) and res["input_hdr"], res
assert all(res["stats"]) and all(res["stat_lbl"]), res
assert res["redacted"] == (True, True), res
assert res["raw_pretty"][0] and res["raw_pretty"][1], res
assert res["filter_tools"] == (True, True) and res["filter_errors"], res
assert res["expand"] == (True, False), res
assert res["escalation"] and res["tabs_kept"], res
assert res["pause"] == (True, True, True, True), res
assert res["copy"] and res["log_view"] and res["log_back"], res
assert res["jump"] == ("AI Agent Mode", "s1"), res
assert res["toggle"] == (True, True, True), res
assert res["rev_hidden"] and res["rev_shown"], res
assert res["clear"] == (True, True) and res["cap"], res
print("model monitor UI test passed")
secrets_store.delete_key("openrouter")
