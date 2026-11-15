"""Planner on a (mock) cloud OpenAI-compatible provider with a key, Coder on (mock) Ollama.
Run: python tests/test_roles.py"""
import os
import sys
import tempfile
import threading
from http.server import HTTPServer

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(here))
sys.path.insert(0, here)

import llm  # noqa: E402
import secrets_store  # noqa: E402
import settings  # noqa: E402
from test_providers import H  # noqa: E402

secrets_store.SERVICE = "TandemAI-test"
srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_port}"
try:
    S = settings.get()
    S.set_provider("openrouter", enabled=True, base_url=base + "/oa")
    S.set_provider("ollama", base_url=base)
    secrets_store.set_key("openrouter", "sk-test")
    assert llm.test_connection("openrouter")[0]
    assert llm.fetch_models("openrouter") == ["a", "b"]
    S.set_role("planner", provider="openrouter", model="a")
    S.set_role("coder", provider="ollama", model="qwen:7b", num_ctx=8192)
    p = llm.call_role("planner", "plan something")
    c = llm.call_role("coder", "write code")
    r = llm.call_role("reviewer", "review")          # defaults to Planner
    assert p["response"] == "hello" and p["provider"] == "openrouter", p
    assert c["response"] == "yo" and c["provider"] == "ollama" and c["thinking"] == "hmm", c
    assert r["provider"] == "openrouter", r
    assert "sk-test" not in open(settings.SETTINGS_FILE, encoding="utf-8").read()
    print("role routing tests passed")
finally:
    secrets_store.delete_key("openrouter")
