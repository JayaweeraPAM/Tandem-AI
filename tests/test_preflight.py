"""Preflight blocks a run on a failing Planner/Coder. Run: python tests/test_preflight.py"""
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

import llm  # noqa: E402
import secrets_store  # noqa: E402
import settings  # noqa: E402

secrets_store.SERVICE = "TandemAI-test"
calls = {"chat": 0}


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
        if self.path == "/api/tags":
            return self._send(200, {"models": [{"name": "qwen2.5-coder:14b"}]})
        self._send(200, {"data": [{"id": "m"}]})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(n))
        calls["chat"] += 1
        assert body.get("max_tokens") == 1, body        # preflight is a 1-token call
        if body["model"] == "nocredit":
            return self._send(402, {"error": {"message": "Insufficient credits"}})
        self._send(200, {"choices": [{"message": {"content": "h"}}], "usage": {}})


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"
S = settings.get()
try:
    S.set_provider("openrouter", enabled=True, base_url=base + "/v1")
    S.set_provider("groq", enabled=True, base_url=base + "/v1")
    S.set_provider("ollama", base_url=base)
    secrets_store.set_key("openrouter", "k1")
    secrets_store.set_key("groq", "k2")
    S.set_role("coder", provider="ollama", model="qwen2.5-coder:14b")

    # ok: cloud planner (1-token call) + local coder (installed)
    S.set_role("planner", provider="openrouter", model="fine")
    assert llm.preflight("planner")["ok"] and llm.preflight("coder")["ok"]
    assert calls["chat"] == 1                                    # only the cloud role chats

    # 402 on the planner blocks, and says why
    S.set_role("planner", model="nocredit")
    r = llm.preflight("planner")
    assert not r["ok"] and "HTTP 402" in r["reason"] and "payment" in r["reason"], r

    # a working fallback lets it through, flagged
    S.set_role("planner", fallback_provider="groq", fallback_model="fine")
    r = llm.preflight("planner")
    assert r["ok"] and r["used_fallback"], r

    # missing key, disabled provider, model not installed locally
    S.set_role("planner", fallback_provider="", fallback_model="", provider="openrouter", model="fine")
    secrets_store.delete_key("openrouter")
    assert "no API key" in llm.preflight("planner")["reason"]
    S.set_role("coder", model="not-pulled:7b")
    assert "not installed" in llm.preflight("coder")["reason"]
    S.set_provider("ollama", enabled=False)
    assert "disabled" in llm.preflight("coder")["reason"]
    print("preflight tests passed")
finally:
    secrets_store.delete_key("openrouter")
    secrets_store.delete_key("groq")
