"""Retry/backoff, fallback and error card. Run: python tests/test_reliability.py"""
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
hits = {"flaky": 0, "down": 0, "ok": 0}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        model = json.loads(self.rfile.read(n))["model"]
        hits[model] = hits.get(model, 0) + 1
        if model == "flaky" and hits[model] <= 2:
            code, body = 429, {"error": {"message": "slow down"}}
        elif model == "down":
            code, body = 503, {"error": {"message": "unavailable"}}
        elif model == "nocredit":
            code, body = 402, {"error": {"message": "Insufficient credits"}}
        elif model == "badkey":
            code, body = 401, {"error": {"message": "invalid key sk-abcdefghijkl"}}
        else:
            code, body = 200, {"choices": [{"message": {"content": "fine"}}],
                               "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}/v1"
llm._backoff_delay = lambda attempt, err: 0.05       # keep the test fast

S = settings.get()
S.set_provider("openrouter", enabled=True, base_url=base)
S.set_provider("groq", enabled=True, base_url=base)
try:
    secrets_store.set_key("openrouter", "k1")
    secrets_store.set_key("groq", "k2")
    notes = []

    # 1. 429 twice, then success on retry
    S.set_role("planner", provider="openrouter", model="flaky", retries=3)
    r = llm.call_role("planner", "x", notify=notes.append)
    assert r["response"] == "fine" and hits["flaky"] == 3 and len(notes) == 2, (r, hits, notes)

    # 2. 5xx exhausts retries -> error card, retried retries+1 times
    S.set_role("planner", model="down", retries=2)
    r = llm.call_role("planner", "x")
    c = r["error_card"]
    assert "error" in r and hits["down"] == 3 and c["kind"] == "server" and c["attempts"] == 3, (r, hits)

    # 3. fallback provider takes over
    S.set_role("planner", fallback_provider="groq", fallback_model="ok")
    r = llm.call_role("planner", "x", notify=notes.append)
    assert r["response"] == "fine" and r["provider"] == "groq" and r.get("used_fallback"), r

    # 4. auth errors are not retried and keys are masked in the card
    S.set_role("planner", model="badkey", fallback_provider="", fallback_model="", retries=3)
    hits["badkey"] = 0
    r = llm.call_role("planner", "x")
    assert hits["badkey"] == 1 and r["error_card"]["kind"] == "auth"
    assert "sk-abcdefghijkl" not in json.dumps(r), r

    # 6. HTTP 402 is never retried; with a fallback it switches immediately and logs which
    S.set_role("planner", provider="openrouter", model="nocredit", retries=5,
               fallback_provider="groq", fallback_model="ok")
    hits["nocredit"] = 0
    notes.clear()
    r = llm.call_role("planner", "x", notify=notes.append)
    assert hits["nocredit"] == 1, hits               # no backoff loop
    assert r["response"] == "fine" and r["provider"] == "groq" and r.get("used_fallback"), r
    assert any("HTTP 402" in n and "groq/ok" in n for n in notes), notes
    # ... and without a fallback the card says payment/402
    S.set_role("planner", fallback_provider="", fallback_model="")
    hits["nocredit"] = 0
    r = llm.call_role("planner", "x")
    c = r["error_card"]
    assert hits["nocredit"] == 1 and c["kind"] == "payment" and c["status"] == 402, (hits, c)
    assert "billing required" in c["hint"], c

    # 5. VRAM heuristic
    import vram
    assert vram.warning("qwen2.5-coder:14b-instruct-q8_0", 16384) and not vram.warning("qwen3:8b", 8192)
    print("reliability tests passed")
finally:
    secrets_store.delete_key("openrouter")
    secrets_store.delete_key("groq")
