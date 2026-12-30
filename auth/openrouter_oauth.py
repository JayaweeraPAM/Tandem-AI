"""Sign in to OpenRouter with OAuth PKCE and keep the key in Windows Credential Manager.

The flow (https://openrouter.ai/docs/use-cases/oauth-pkce):
  1. a random code_verifier and its S256 code_challenge
  2. a one-shot HTTP server on 127.0.0.1 (a free port, or 3000 when free) waiting for /callback
  3. the browser opens openrouter.ai/auth?callback_url=...&code_challenge=...; the user signs in there (Google
     or any other OpenRouter login)
  4. /callback?code=... -> POST /api/v1/auth/keys {code, code_verifier} -> the user's sk-or-v1-... key
  5. keyring.set_password("TandemAI_OpenRouter", "api_key", key); the server stops

Nothing here blocks the caller: SignIn runs on a daemon thread and reports through on_state(state, info).
The key is never returned to the page: get_account_info() gives a masked prefix only.
"""
from __future__ import annotations

import base64
import hashlib
import secrets
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Callable, Optional

SERVICE = "TandemAI_OpenRouter"
USERNAME = "api_key"
SITE = "https://openrouter.ai"                  # overridable in tests
API = "https://openrouter.ai/api/v1"
TIMEOUT_S = 180
PREFERRED_PORT = 3000

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Tandem AI</title>
<style>html,body{{height:100%;margin:0}}body{{display:grid;place-items:center;background:#0b0b0e;
font:15px/1.5 system-ui,-apple-system,'Segoe UI',sans-serif;color:rgba(255,246,232,.94)}}
.card{{background:#1a1715;border:1px solid rgba(255,225,185,.14);border-radius:18px;padding:32px 40px;
text-align:center;box-shadow:0 12px 40px rgba(0,0,0,.45)}}h1{{font-size:18px;margin:0 0 6px;color:{color}}}
p{{margin:0;color:rgba(236,220,196,.68)}}</style></head><body><div class="card"><h1>{title}</h1><p>{text}</p>
</div></body></html>"""


def _kr():
    import keyring
    return keyring


def make_pkce() -> tuple:
    """(code_verifier, code_challenge): 96 url-safe characters and base64url(sha256(verifier)) without padding."""
    verifier = secrets.token_urlsafe(72)[:96]
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def get_api_key() -> str:
    try:
        return _kr().get_password(SERVICE, USERNAME) or ""
    except Exception:
        return ""


def _save_key(key: str) -> None:
    _kr().set_password(SERVICE, USERNAME, key)
    _refresh_redaction()


def _refresh_redaction() -> None:
    try:
        import redact
        redact.refresh()
    except Exception:
        pass


def logout() -> None:
    try:
        _kr().delete_password(SERVICE, USERNAME)
    except Exception:
        pass                                    # nothing stored
    _refresh_redaction()


def mask(key: str) -> str:
    if not key:
        return ""
    prefix = "sk-or-v1-" if key.startswith("sk-or-v1-") else key[:3]
    return f"{prefix}…{key[-4:]}" if len(key) > len(prefix) + 4 else prefix + "…"


def get_account_info(timeout: float = 8, key: str = "") -> dict:
    """{signed_in, masked, label, usage, limit, limit_remaining, is_free_tier, ok, error}. Never the key.
    `key`: ask about this key (one pasted in Settings) instead of the signed-in account's."""
    key = key or get_api_key()
    if not key:
        return {"signed_in": False}
    info = {"signed_in": True, "masked": mask(key), "label": "", "usage": None, "limit": None,
            "limit_remaining": None, "is_free_tier": None, "ok": False, "error": ""}
    try:
        import requests
        r = requests.get(API + "/auth/key", headers={"Authorization": f"Bearer {key}"}, timeout=timeout)
        if r.status_code == 401:
            info["error"] = "OpenRouter rejected the saved key (revoked?). Sign in again."
            return info
        r.raise_for_status()
        d = (r.json() or {}).get("data") or {}
        for k in ("label", "usage", "limit", "limit_remaining", "limit_reset", "is_free_tier", "usage_daily",
                  "usage_weekly", "usage_monthly", "expires_at"):
            if k in d:
                info[k] = d[k]
        fr = d.get("free_model_daily_requests")
        if isinstance(fr, dict):                       # free models: N requests per day, resets at 00:00 UTC
            info["free_requests"] = {k: fr.get(k) for k in ("used", "limit", "remaining")}
        lab = info["label"] if isinstance(info["label"], str) else ""
        # OpenRouter names a key after itself ("sk-or-v1-195...e3f") unless the user renamed it: not a name to show
        info["label"] = "" if (key in lab or lab.startswith("sk-or-")) else lab
        info["ok"] = True
        try:                                           # the account's credit balance (all keys)
            c = requests.get(API + "/credits", headers={"Authorization": f"Bearer {key}"}, timeout=timeout)
            if c.ok:
                cd = (c.json() or {}).get("data") or {}
                if "total_credits" in cd:
                    info["credits"] = {"total": cd.get("total_credits"), "used": cd.get("total_usage")}
        except Exception:
            pass
    except Exception as e:
        info["error"] = f"Could not reach OpenRouter ({type(e).__name__})"
    return info


class SignIn:
    """One PKCE sign-in. start() returns at once; on_state gets waiting -> exchanging -> signed_in | error |
    cancelled (info carries 'error' text). The key is stored by the flow itself."""

    def __init__(self, on_state: Callable[[str, dict], None] = lambda s, i: None, timeout: float = TIMEOUT_S,
                 open_browser: Callable[[str], object] = None):
        self.on_state = on_state
        self.timeout = timeout
        self.open_browser = open_browser or webbrowser.open
        self.verifier, self.challenge = make_pkce()
        self.state_token = secrets.token_urlsafe(16)
        self.state = "idle"
        self.error = ""
        self._cancel = threading.Event()
        self._done = threading.Event()
        self._server: Optional[HTTPServer] = None
        self.thread: Optional[threading.Thread] = None
        self.auth_url = ""

    # -- public ---------------------------------------------------------------------------------------
    def start(self) -> "SignIn":
        self._server = self._bind()
        port = self._server.server_address[1]
        callback = f"http://localhost:{port}/callback"
        self.auth_url = (SITE + "/auth?" + urllib.parse.urlencode({
            # no extra query on the callback: OpenRouter appends ?code=... itself. PKCE (the verifier never
            # leaves this process) is what binds the code to this session.
            "callback_url": callback,
            "code_challenge": self.challenge, "code_challenge_method": "S256"}))
        self.thread = threading.Thread(target=self._run, name="openrouter-signin", daemon=True)
        self.thread.start()
        return self

    def cancel(self) -> None:
        self._cancel.set()

    def wait(self, timeout: Optional[float] = None) -> bool:
        return self._done.wait(timeout)

    @property
    def done(self) -> bool:
        return self._done.is_set()

    # -- internals ------------------------------------------------------------------------------------
    def _bind(self) -> HTTPServer:
        flow = self

        class Handler(BaseHTTPRequestHandler):
            timeout = 5                                 # an idle preconnect never stalls the loop

            def log_message(self, *a):                  # never print the code to the console
                pass

            def do_GET(self):
                u = urllib.parse.urlparse(self.path)
                if u.path != "/callback":
                    self.send_error(404)
                    return
                q = urllib.parse.parse_qs(u.query)
                code = (q.get("code") or [""])[0]
                st = (q.get("state") or [""])[0]
                if st and st != flow.state_token:
                    flow._page(self, False, "This sign-in link does not belong to this Tandem AI session.")
                    flow._finish("error", "the callback's state did not match")
                    return
                if not code:
                    flow._page(self, False, "OpenRouter did not send a sign-in code. Try again from Tandem AI.")
                    flow._finish("error", "no code in the callback")
                    return
                flow._set("exchanging")
                ok, err = flow._exchange(code)
                flow._page(self, ok, "" if ok else err)
                flow._finish("signed_in" if ok else "error", err)

        try:
            return HTTPServer(("127.0.0.1", PREFERRED_PORT), Handler)
        except OSError:
            return HTTPServer(("127.0.0.1", 0), Handler)

    def _page(self, handler, ok: bool, text: str) -> None:
        html = PAGE.format(color="#F2B45E" if ok else "#FF6B5E",
                           title="Signed in to Tandem AI." if ok else "Sign-in failed",
                           text="You can close this tab." if ok else text)
        body = html.encode("utf-8")
        handler.send_response(200 if ok else 400)
        handler.send_header("Content-Type", "text/html; charset=utf-8")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store")
        handler.end_headers()
        handler.wfile.write(body)

    def _exchange(self, code: str) -> tuple:
        try:
            import requests
            r = requests.post(API + "/auth/keys", json={"code": code, "code_verifier": self.verifier,
                                                        "code_challenge_method": "S256"}, timeout=20)
            if r.status_code >= 400:
                return False, f"OpenRouter refused the sign-in code (HTTP {r.status_code})."
            key = str((r.json() or {}).get("key") or "").strip()
            if not key:
                return False, "OpenRouter sent no API key."
            _save_key(key)
            return True, ""
        except Exception as e:
            return False, f"Could not finish sign-in ({type(e).__name__})."

    def _set(self, state: str, error: str = "") -> None:
        self.state, self.error = state, error
        try:
            self.on_state(state, {"error": error} if error else {})
        except Exception:
            pass

    def _finish(self, state: str, error: str = "") -> None:
        if not self._done.is_set():
            self._set(state, error)
            self._done.set()

    def _run(self) -> None:
        srv = self._server
        srv.timeout = 0.25
        self._set("waiting")
        try:
            self.open_browser(self.auth_url)
        except Exception:
            pass
        deadline = time.monotonic() + self.timeout
        try:
            while not self._done.is_set():
                if self._cancel.is_set():
                    self._finish("cancelled")
                    break
                if time.monotonic() > deadline:
                    self._finish("error", "Sign-in timed out: the browser never came back to Tandem AI.")
                    break
                srv.handle_request()
        finally:
            srv.server_close()
