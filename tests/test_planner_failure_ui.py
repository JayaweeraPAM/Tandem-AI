"""UI test: a 402 from the Planner shows the failure dialog, never a plan.
Run: python tests/test_planner_failure_ui.py   (temp APPDATA; needs a display)"""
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
os.environ.setdefault("PYTHONIOENCODING", "utf-8")


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body):
        d = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(d)))
        self.end_headers()
        self.wfile.write(d)

    def do_GET(self):
        self._send(200, {"data": [{"id": "m"}]})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        self._send(402, {"error": {"message": "Insufficient credits"}})


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()

import customtkinter as ctk  # noqa: E402
import settings  # noqa: E402

S = settings.get()
S.set_provider("openai_compat", enabled=True, base_url=f"http://127.0.0.1:{srv.server_port}/v1")
S.set_role("planner", provider="openai_compat", model="m", retries=3)
S.set_ui(run_mode="auto")      # even in Auto-run a generic fallback plan is never auto-approved
S.set_provider("ollama", base_url=f"http://127.0.0.1:{srv.server_port}")   # coder preflight passes

import agent  # noqa: E402

a = agent.AgentGUI()
res = {}


def walk(w):
    yield w
    for c in w.winfo_children():
        yield from walk(c)


def texts(top):
    return [w.cget("text") for w in walk(top) if isinstance(w, (ctk.CTkLabel, ctk.CTkButton))]


def tops():
    return [w for w in a.winfo_children() if isinstance(w, ctk.CTkToplevel)]


def check_failure():
    t = [x for x in tops() if x.title() == "Planner failed"]
    res["dialog"] = bool(t)
    res["plan_modal_open"] = a.plan_section.reviewing
    if t:
        tx = " | ".join(texts(t[0]))
        res["has_402"] = "HTTP 402" in tx and "billing required" in tx
        res["buttons"] = all(k in tx for k in ("Retry", "Switch planner provider",
                                               "Use built-in plan (generic)"))
        res["generic_btn"] = [w for w in walk(t[0]) if isinstance(w, ctk.CTkButton)
                              and "generic" in w.cget("text")][0]
    res["agent_started"] = a._agent_running and getattr(a, "_agent_thread_started", False)


def click_generic():
    res["generic_btn"].invoke()


def check_generic():
    ps = a.plan_section
    res["titles"] = [x.title() for x in tops()]
    res["generic_modal"] = ps.reviewing and "GENERIC" in ps.reason_lbl.cget("text")
    res["not_bound_enter"] = ps.reviewing and str(ps.approve_btn.cget("state")) == "normal"         and a._agent_running                                   # waiting for a click, never auto-approved
    a.destroy()


a._composer_placeholder_off()
a.agent_goal_box.insert("1.0", "build a landing page")
a.after(300, a.start_agent_pipeline)
a.after(6000, check_failure)
a.after(6500, click_generic)
a.after(7500, check_generic)
a.update()
a.mainloop()
res.pop("generic_btn", None)
print(res)
assert res.get("dialog") and not res.get("plan_modal_open"), res
assert res.get("has_402") and res.get("buttons"), res
assert res.get("generic_modal") and res.get("not_bound_enter"), res
print("planner failure UI test passed")
