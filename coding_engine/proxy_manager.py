"""Tandem's lifecycle manager for its proxy process (proxy/start_proxy.py on 127.0.0.1:8082).

  ensure_running()  reuse a healthy Tandem proxy, else start one; never a second copy, never another port
  stop() / restart()
  status()          running / stopped / conflict, PID, upstream, totals
  test(probe)       reach the upstream through the proxy
  events(after)     the proxy's request log (for the Model Monitor)

Port 8082 held by something that is not Tandem's proxy is reported as a conflict (with the owner when the
OS says), never worked around. The client token Claude Code presents lives in Credential Manager.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Optional

from proxy import config as pc

log = logging.getLogger("tandem.coding_engine.proxy")
ROOT = Path(__file__).resolve().parent.parent
START_SCRIPT = ROOT / "proxy" / "start_proxy.py"
START_TIMEOUT_S = 20


class ProxyError(RuntimeError):
    """kind: port_conflict | start_failed | missing_dependency | token_mismatch | not_running"""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind, self.message = kind, message


def _http(method: str, path: str, token: str = "", timeout: float = 3.0, body: Optional[dict] = None):
    """(status, json|None). status 0 = nothing answered."""
    data = json.dumps(body).encode() if body is not None else (b"" if method == "POST" else None)
    req = urllib.request.Request(pc.ORIGIN + path, data=data, method=method)
    if token:
        req.add_header("x-api-key", token)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            return r.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8", "replace"))
        except ValueError:
            return e.code, None
    except (urllib.error.URLError, OSError, ValueError):
        return 0, None


def port_owner() -> str:
    try:
        import psutil
        for c in psutil.net_connections(kind="tcp"):
            if c.laddr and c.laddr.port == pc.PORT and c.status == psutil.CONN_LISTEN and c.pid:
                try:
                    return f"{psutil.Process(c.pid).name()} (PID {c.pid})"
                except Exception:
                    return f"PID {c.pid}"
    except Exception:
        pass
    return ""


def _port_open() -> bool:
    import socket
    s = socket.socket()
    s.settimeout(0.5)
    try:
        return s.connect_ex((pc.HOST, pc.PORT)) == 0
    finally:
        s.close()


class ProxyManager:
    def __init__(self):
        self._lock = threading.RLock()
        self._proc: Optional[subprocess.Popen] = None     # set only when THIS Tandem started the proxy
        self.last_error = ""

    # -- token -----------------------------------------------------------------------------------
    @staticmethod
    def token() -> str:
        """The client token (created once, kept in Credential Manager next to the provider keys)."""
        import secrets_store
        tok = secrets_store.get_key(pc.CLIENT_TOKEN_ID)
        if not tok:
            tok = "tandem-" + secrets.token_urlsafe(32)
            try:
                secrets_store.set_key(pc.CLIENT_TOKEN_ID, tok)
            except Exception as e:                 # no keyring: the token lives only for this session
                log.warning("Could not store the proxy token (%s); it lasts until Tandem exits", e)
                os.environ.setdefault("TANDEM_PROXY_TOKEN_SESSION", tok)
                tok = os.environ["TANDEM_PROXY_TOKEN_SESSION"]
        try:
            import redact
            redact.register(tok)                   # never shown in a log or the monitor
        except Exception:
            pass
        return tok

    # -- probes ----------------------------------------------------------------------------------
    def health(self) -> dict:
        """{'state': running | stopped | conflict, ...}"""
        code, data = _http("GET", "/health", timeout=2.0)
        if code == 200 and isinstance(data, dict) and data.get("service") == pc.SERVICE_NAME:
            return {"state": "running", **data}
        if code or _port_open():
            owner = port_owner()
            return {"state": "conflict", "owner": owner,
                    "message": f"Port {pc.PORT} on {pc.HOST} is in use by {owner or 'another program'}, not "
                               f"Tandem's proxy. Tandem only uses {pc.BASE_URL}: close that program, then start "
                               f"the proxy again."}
        return {"state": "stopped"}

    def status(self) -> dict:
        h = self.health()
        out = {"endpoint": pc.BASE_URL, "state": h["state"], "pid": h.get("pid"), "message": h.get("message", ""),
               "managed": self._proc is not None and self._proc.poll() is None, "last_error": self.last_error}
        if h["state"] == "running":
            code, st = _http("GET", "/tandem/status", self.token())
            if code == 200 and st:
                out.update(upstream=st.get("upstream"), credential=st.get("credential"), totals=st.get("totals"),
                           uptime_s=st.get("uptime_s"), active_requests=st.get("active_requests"))
            elif code == 401:
                out.update(state="token_mismatch", message="A Tandem proxy is running but does not accept this "
                                                           "Tandem's token. Restart the proxy.")
        return out

    # -- lifecycle -------------------------------------------------------------------------------
    def ensure_running(self) -> dict:
        with self._lock:
            h = self.health()
            if h["state"] == "running":
                code, _ = _http("GET", "/tandem/status", self.token())
                if code == 200:
                    return self.status()               # reuse: never a duplicate
                self._kill_pid(h.get("pid"))           # ours (identified by /health) but a stale token
                self._wait_down()
            elif h["state"] == "conflict":
                self.last_error = h["message"]
                raise ProxyError("port_conflict", h["message"])
            return self._spawn()

    def _spawn(self) -> dict:
        if not START_SCRIPT.is_file():
            raise ProxyError("start_failed", f"{START_SCRIPT} is missing")
        pc.PROXY_DIR.mkdir(parents=True, exist_ok=True)
        env = dict(os.environ)
        for k in list(env):                           # the proxy needs no Anthropic/OpenAI env of the parent
            if k.upper().startswith(("ANTHROPIC_", "OPENAI_", "CLAUDE_")):
                env.pop(k)
        env["TANDEM_PROXY_TOKEN"] = self.token()
        env["PYTHONUNBUFFERED"] = "1"
        if str(pc.PROXY_DIR) != str(Path(os.environ.get("APPDATA", "")) / "TandemAI" / "proxy"):
            env["TANDEM_PROXY_DIR"] = str(pc.PROXY_DIR)
        flags = 0
        if os.name == "nt":
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        errf = open(pc.PROXY_DIR / "proxy.stderr.log", "w", encoding="utf-8")
        exe = sys.executable
        if exe.lower().endswith("pythonw.exe"):
            exe = exe[:-5] + ".exe" if os.path.exists(exe[:-5] + ".exe") else exe
        self._proc = subprocess.Popen([exe, "-u", str(START_SCRIPT)], cwd=str(ROOT), env=env,
                                      stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=errf,
                                      creationflags=flags, close_fds=True)
        deadline = time.time() + START_TIMEOUT_S
        while time.time() < deadline:
            rc = self._proc.poll()
            if rc is not None:
                errf.close()
                tail = (pc.PROXY_DIR / "proxy.stderr.log").read_text(encoding="utf-8", errors="replace")[-1500:]
                self._proc = None
                kind = {2: "port_conflict", 3: "start_failed", 4: "missing_dependency"}.get(rc, "start_failed")
                msg = tail.strip() or f"the proxy exited with code {rc}"
                if rc == 3:                            # raced another starter: use that one
                    if self.health()["state"] == "running":
                        return self.status()
                self.last_error = msg
                raise ProxyError(kind, msg)
            if self.health()["state"] == "running":
                self.last_error = ""
                log.info("Tandem proxy started on %s (PID %s)", pc.BASE_URL, self._proc.pid)
                return self.status()
            time.sleep(0.25)
        self._kill_pid(self._proc.pid)
        self._proc = None
        self.last_error = f"the proxy did not answer on {pc.BASE_URL} within {START_TIMEOUT_S} s"
        raise ProxyError("start_failed", self.last_error)

    def stop(self) -> dict:
        with self._lock:
            h = self.health()
            if h["state"] == "running":
                _http("POST", "/tandem/shutdown", self.token(), timeout=3)
                if not self._wait_down(6):
                    self._kill_pid(h.get("pid"))
                    self._wait_down(4)
            if self._proc is not None:
                try:
                    self._proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
                self._proc = None
            return self.status()

    def restart(self) -> dict:
        with self._lock:
            self.stop()
            return self.ensure_running()

    def shutdown_if_managed(self) -> None:
        """App exit: stop the proxy only if this Tandem started it."""
        if self._proc is not None and self._proc.poll() is None:
            try:
                self.stop()
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass

    def _wait_down(self, seconds: float = 5) -> bool:
        end = time.time() + seconds
        while time.time() < end:
            if self.health()["state"] == "stopped":
                return True
            time.sleep(0.2)
        return False

    @staticmethod
    def _kill_pid(pid) -> None:
        """Only kills a process that really is our start_proxy.py."""
        if not pid:
            return
        try:
            import psutil
            p = psutil.Process(int(pid))
            if any("start_proxy.py" in part for part in p.cmdline()):
                p.kill()
        except Exception:
            pass

    # -- upstream --------------------------------------------------------------------------------
    def test(self, probe: bool = False) -> dict:
        h = self.health()
        if h["state"] != "running":
            return {"ok": False, "message": h.get("message") or "The proxy is not running."}
        code, data = _http("POST", "/tandem/test" + ("?probe=1" if probe else ""), self.token(), timeout=120)
        if code == 200 and isinstance(data, dict):
            return data
        return {"ok": False, "message": f"the proxy answered HTTP {code}" if code else "no answer from the proxy"}

    def last_seq(self) -> int:
        code, st = _http("GET", "/tandem/status", self.token())
        return int((st or {}).get("last_seq") or 0) if code == 200 else 0

    def events(self, after: int = 0) -> list:
        code, data = _http("GET", f"/tandem/events?after={int(after)}", self.token(), timeout=3)
        return (data or {}).get("events", []) if code == 200 else []


manager = ProxyManager()
