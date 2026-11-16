"""The plan card shows complexity, reasoning and 'Planner chose N steps'. Needs a display."""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

PLAN = {"complexity": "high", "reasoning": "Big refactor across many files; split by module.",
        "steps": [{"id": f"s{i}", "title": f"Step {i}", "instruction": f"Do {i}",
                   "files": [f"f{i}.py"], "acceptance_check": "tests pass",
                   "depends_on": [f"s{i-1}"] if i > 1 else []} for i in range(1, 15)]}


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
        self._send({"data": [{"id": "m"}]})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self._send({"choices": [{"message": {"content": json.dumps(PLAN)}}], "usage": {}})


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"

import customtkinter as ctk  # noqa: E402
import settings  # noqa: E402

S = settings.get()
S.set_provider("openai_compat", enabled=True, base_url=base + "/v1")
S.set_provider("ollama", base_url=base)
S.set_role("planner", provider="openai_compat", model="m", retries=0)
S.set_role("coder", provider="ollama", model="qwen2.5-coder:14b")

import agent  # noqa: E402

a = agent.AgentGUI()
res = {}


def walk(w):
    yield w
    for c in w.winfo_children():
        yield from walk(c)


def check():
    ps = a.plan_section
    res["modal"] = ps.reviewing                                   # plan waits in the right panel
    labels = [str(w.cget("text")) for w in walk(ps) if isinstance(w, ctk.CTkLabel)]
    res["headline"] = ps.count_lbl.cget("text").strip() == "14 steps" and "high" in ps.sub_lbl.cget("text")
    res["reasoning"] = "Big refactor" in ps.reason_lbl.cget("text")
    res["steps_shown"] = sum(1 for t in labels if t.startswith("Step ")) == 14
    res["no_up_to"] = not any("Up to" in t for t in labels)
    feed = [str(w.cget("text")) for w in walk(a.ai_feed) if isinstance(w, ctk.CTkLabel)]
    res["feed_card"] = any("Planner chose 14 steps" in t for t in feed)
    res["no_modal"] = not [w for w in a.winfo_children() if isinstance(w, ctk.CTkToplevel)]
    a.destroy()


a._composer_placeholder_off()
a.agent_goal_box.insert("1.0", "refactor the whole thing")
a.after(300, a.start_agent_pipeline)
a.after(6000, check)
a.update()
a.mainloop()
print(res)
assert all(res.get(k) for k in ("modal", "headline", "reasoning", "steps_shown", "no_up_to", "feed_card", "no_modal")), res
print("plan card UI test passed")
