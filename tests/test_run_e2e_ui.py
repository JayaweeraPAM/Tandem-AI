"""End to end through the real UI with mock Planner (OpenAI-style) and Coder (Ollama):
plan -> approve -> steps run -> checklist updates -> Planner confirms completion.
Needs a display. Run: python tests/test_run_e2e_ui.py"""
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

PLAN = {"complexity": "low", "reasoning": "Two small files.", "steps": [
    {"id": "s1", "title": "Write a.txt", "instruction": "write a", "files": ["a.txt"],
     "acceptance_check": "exists", "depends_on": []},
    {"id": "s2", "title": "Write b.txt", "instruction": "write b", "files": ["b.txt"],
     "acceptance_check": "exists", "depends_on": ["s1"]}]}
seen = {"planner": [], "coder": 0}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, body):
        d = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(d)))
        self.end_headers()
        self.wfile.write(d)

    def do_GET(self):
        self._send({"data": [{"id": "m"}], "models": [{"name": "qwen2.5-coder:14b"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        if self.path.endswith("/api/chat"):                       # coder (Ollama)
            seen["coder"] += 1
            n = seen["coder"]
            tool = (json.dumps({"tool": "write_file", "path": f"f{(n + 1) // 2}.txt",
                                "content": "hello world, hello world, hello"}) if n % 2 else
                    json.dumps({"tool": "step_done", "message": "done"}))
            return self._send({"message": {"content": tool}, "done": True,
                               "prompt_eval_count": 1, "eval_count": 1})
        prompt = body["messages"][0]["content"]                   # planner (OpenAI-style)
        if "A run is in progress" in prompt:
            kind = "final" if "All steps are done" in prompt else "mid"
            seen["planner"].append(kind)
            ops = ([{"op": "done", "summary": "Both files written"}] if kind == "final"
                   else [{"op": "continue"}])
            text = json.dumps({"ops": ops, "note": "ok"})
        else:
            seen["planner"].append("create")
            text = json.dumps(PLAN)
        self._send({"choices": [{"message": {"content": text}}], "usage": {}})


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"

import customtkinter as ctk  # noqa: E402
import settings  # noqa: E402

S = settings.get()
S.set_provider("openai_compat", enabled=True, base_url=base + "/v1")
S.set_provider("ollama", base_url=base)
S.set_role("planner", provider="openai_compat", model="m", retries=0)
S.set_role("coder", provider="ollama", model="qwen2.5-coder:14b", retries=0)

import agent  # noqa: E402

a = agent.AgentGUI()
res = {}


def walk(w):
    yield w
    for c in w.winfo_children():
        yield from walk(c)


def tops():
    return [w for w in a.winfo_children() if isinstance(w, ctk.CTkToplevel)]


def approve():
    res["plan_modal"] = a.plan_section.reviewing
    if a.plan_section.reviewing:
        a.plan_section.approve_btn.invoke()


def finish():
    labels = [str(w.cget("text")) for w in walk(a.checklist) if isinstance(w, ctk.CTkLabel)]
    res["checklist_done"] = labels.count("✓") == 2 and a.plan_section.count_lbl.cget("text").strip() == "2 / 2 completed"
    feed = [str(w.cget("text")) for w in walk(a.ai_feed) if isinstance(w, ctk.CTkLabel)]
    res["headline"] = any("Planner chose 2 steps" in t for t in feed)
    res["running"] = a._agent_running
    res["status"] = a.ai_status_lbl.cget("text")
    res["files"] = sorted(os.listdir(a.current_workspace_path))
    res["planner_calls"] = list(seen["planner"])
    a.destroy()


a._composer_placeholder_off()
a.agent_goal_box.insert("1.0", "write two files")
a.after(300, a.start_agent_pipeline)
a.after(5000, approve)
a.after(14000, finish)
a.update()
a.mainloop()
print(res)
assert res["plan_modal"] and res["headline"], res
assert res["checklist_done"] and not res["running"] and res["status"] == "Complete", res
assert res["planner_calls"] == ["create", "final"], res       # not once per step
assert "f1.txt" in res["files"] and "f2.txt" in res["files"], res
print("run e2e UI test passed")
