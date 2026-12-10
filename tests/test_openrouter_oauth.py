"""OpenRouter sign-in (auth/openrouter_oauth.py) and its wiring into secrets_store and the web bridge.
No network: a fake OpenRouter on 127.0.0.1 answers /api/v1/auth/keys and /api/v1/auth/key, and the "browser" is a
function that calls the callback URL. Throwaway keyring services only.

Run: python tests/test_openrouter_oauth.py      (also collected by pytest)
"""
import base64
import hashlib
import json
import os
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import secrets_store  # noqa: E402
from auth import openrouter_oauth as oro  # noqa: E402

oro.SERVICE = "TandemAI_OpenRouter-test"          # never touch the real entry
secrets_store.SERVICE = "TandemAI-test"
KEY = "sk-or-v1-0123456789abcdef0123456789abcdef9f2c"


class Fake(BaseHTTPRequestHandler):
    exchange_status = 200
    seen = []
    label = "Tandem laptop"

    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        Fake.seen.append(data)
        if self.path != "/api/v1/auth/keys" or Fake.exchange_status != 200:
            return self._json(Fake.exchange_status if Fake.exchange_status != 200 else 404, {"error": "bad"})
        self._json(200, {"key": KEY})

    def do_GET(self):
        if self.path == "/api/v1/auth/key" and self.headers.get("Authorization") == f"Bearer {KEY}":
            return self._json(200, {"data": {"label": Fake.label, "usage": 1.5, "limit": 10,
                                             "limit_remaining": 8.5, "is_free_tier": False, "usage_daily": 0.25,
                                             "usage_weekly": 1.0, "usage_monthly": 1.5,
                                             "free_model_daily_requests": {"used": 56, "limit": 50, "remaining": 0}}})
        if self.path == "/api/v1/credits" and self.headers.get("Authorization") == f"Bearer {KEY}":
            return self._json(200, {"data": {"total_credits": 10, "total_usage": 1.5}})
        self._json(401, {"error": "no"})


srv = HTTPServer(("127.0.0.1", 0), Fake)
threading.Thread(target=srv.serve_forever, daemon=True).start()
oro.API = f"http://127.0.0.1:{srv.server_address[1]}/api/v1"
oro.PREFERRED_PORT = 0                               # tests never take port 3000


def browser(query: str, pages: list):
    """A 'browser' that lands on the callback with `query` (or does nothing when query is None)."""
    def open_(url):
        assert url.startswith(oro.SITE + "/auth?")
        cb = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["callback_url"][0]
        assert cb.startswith("http://localhost:") and cb.endswith("/callback")
        if query is None:
            return

        def go():
            target = cb.replace("localhost", "127.0.0.1") + query
            try:
                with urllib.request.urlopen(target, timeout=10) as r:
                    pages.append((r.status, r.read().decode()))
            except urllib.error.HTTPError as e:
                pages.append((e.code, e.read().decode()))
        threading.Thread(target=go, daemon=True).start()
    return open_


def run(query, timeout=10):
    states, pages = [], []
    flow = oro.SignIn(lambda s, i: states.append((s, i.get("error", ""))), timeout=timeout,
                      open_browser=browser(query, pages)).start()
    assert flow.wait(timeout + 5), "flow did not finish"
    flow.thread.join(5)
    return flow, states, pages


def test_pkce():
    v, c = oro.make_pkce()
    assert 43 <= len(v) <= 128 and "=" not in c
    assert c == base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()
    assert oro.make_pkce()[0] != v


def test_sign_in_stores_the_key():
    oro.logout()
    Fake.exchange_status, Fake.seen[:] = 200, []
    flow, states, pages = run("?code=abc")
    assert [s for s, _ in states] == ["waiting", "exchanging", "signed_in"], states
    assert pages and pages[0][0] == 200 and "Signed in to Tandem AI." in pages[0][1]
    assert Fake.seen[0] == {"code": "abc", "code_verifier": flow.verifier, "code_challenge_method": "S256"}
    assert oro.get_api_key() == KEY
    assert not flow.thread.is_alive()                 # the one-shot server is gone


def test_failures_store_nothing():
    for query, status, why in (("?state=wrong&code=abc", 200, "state"), ("?foo=1", 200, "no code"),
                               ("?code=abc", 400, "HTTP 400"), (None, 200, "timed out")):
        oro.logout()
        Fake.exchange_status = status
        flow, states, pages = run(query, timeout=1.5 if query is None else 10)
        assert states[-1][0] == "error" and why in states[-1][1], (query, states)
        assert oro.get_api_key() == "", query
        if query is not None:
            assert pages and pages[0][0] == 400 and "Sign-in failed" in pages[0][1]
    Fake.exchange_status = 200


def test_cancel():
    oro.logout()
    states = []
    flow = oro.SignIn(lambda s, i: states.append(s), open_browser=lambda u: None).start()
    flow.cancel()
    assert flow.wait(5) and states[-1] == "cancelled"


def test_account_info_and_logout():
    oro._save_key(KEY)
    info = oro.get_account_info()
    assert info["signed_in"] and info["ok"] and info["masked"] == "sk-or-v1-…9f2c"
    assert info["limit_remaining"] == 8.5 and info["label"] == "Tandem laptop"
    assert KEY not in json.dumps(info)
    assert info["usage_daily"] == 0.25 and info["usage_monthly"] == 1.5
    assert info["free_requests"] == {"used": 56, "limit": 50, "remaining": 0}
    assert info["credits"] == {"total": 10, "used": 1.5}
    Fake.label = "sk-or-v1-195...e3f"                 # OpenRouter's default label is the masked key: not a name
    assert oro.get_account_info()["label"] == ""
    Fake.label = "Tandem laptop"
    oro.logout()
    assert oro.get_api_key() == "" and oro.get_account_info() == {"signed_in": False}


def test_secrets_store_falls_back_to_the_signed_in_key():
    oro.logout()
    secrets_store.delete_key("openrouter")
    assert secrets_store.get_key("openrouter") == ""
    oro._save_key(KEY)
    assert secrets_store.get_key("openrouter") == KEY and secrets_store.has_key("openrouter")
    assert secrets_store.get_key("groq") == ""                   # only OpenRouter falls back
    secrets_store.set_key("openrouter", "sk-or-v1-PASTEDKEY000000")
    assert secrets_store.get_key("openrouter") == KEY                  # the signed-in account wins over a pasted key
    oro.logout()
    assert secrets_store.get_key("openrouter") == "sk-or-v1-PASTEDKEY000000"   # signing out brings it back
    secrets_store.delete_key("openrouter")


def test_bridge_account_calls():
    import webbridge
    api = webbridge.Api(workspace=tmp)
    st = api.init()
    assert st["account"] == {"signed_in": False, "masked": ""}
    oro._save_key(KEY)
    st = api.init()
    assert st["account"]["signed_in"] and KEY not in json.dumps(st)
    api.events()
    assert api.openrouter_sign_out() == {"ok": True}
    kinds = [e["type"] for e in api.events()["events"]]
    assert "account" in kinds and "agents" in kinds, kinds
    assert oro.get_api_key() == "" and api.account_status() == {"signed_in": False, "masked": ""}


if __name__ == "__main__":
    try:
        for name, fn in list(globals().items()):
            if name.startswith("test_") and callable(fn):
                fn()
                print("ok", name)
    finally:
        oro.logout()
        secrets_store.delete_key("openrouter")
    print("openrouter oauth tests passed")
