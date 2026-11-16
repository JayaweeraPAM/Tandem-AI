"""A failing Planner provider blocks the run before any planning. Needs a display."""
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

hits = {"post": 0}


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
        self._send(200, {"data": [{"id": "m"}], "models": [{"name": "qwen2.5-coder:14b"}]})

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        hits["post"] += 1
        self._send(402, {"error": {"message": "Insufficient credits"}})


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
secrets_store.set_key("openrouter", "k1")
S.set_role("planner", provider="openrouter", model="m", retries=3)
S.set_role("coder", provider="ollama", model="qwen2.5-coder:14b")

import agent  # noqa: E402

a = agent.AgentGUI()
res = {}


def walk(w):
    yield w
    for c in w.winfo_children():
        yield from walk(c)


def check():
    res["blocked_card"] = any(isinstance(w, ctk.CTkLabel) and "Run blocked" in str(w.cget("text"))
                              for w in walk(a.ai_feed))
    res["402_shown"] = any(isinstance(w, ctk.CTkLabel) and "HTTP 402" in str(w.cget("text"))
                           for w in walk(a.ai_feed))
    res["dialogs"] = [w.title() for w in a.winfo_children() if isinstance(w, ctk.CTkToplevel)]
    res["running"] = a._agent_running
    res["chat_posts"] = hits["post"]
    a.destroy()


a._composer_placeholder_off()
a.agent_goal_box.insert("1.0", "build a landing page")
a.after(300, a.start_agent_pipeline)
a.after(6000, check)
a.update()
a.mainloop()
secrets_store.delete_key("openrouter")
print(res)
assert res["blocked_card"] and res["402_shown"], res
assert res["dialogs"] == [] and not res["running"], res
assert res["chat_posts"] == 1, res            # only the 1-token preflight; planning never ran
print("preflight UI test passed")
