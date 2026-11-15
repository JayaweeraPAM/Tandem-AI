"""Cancel-safe process management.

Every child process is started in its own process group and registered, so Stop (and app exit)
can kill the whole tree: servers, npm, browsers. On Windows that is `taskkill /T /F`; elsewhere
a signal to the process group.
"""
from __future__ import annotations

import atexit
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Callable, Optional

WIN = sys.platform == "win32"
_lock = threading.Lock()
_registry = set()          # live Popen objects started through this module


class Proc:
    """A tracked background process whose output goes to a log file."""

    def __init__(self, cmd, cwd=None, env=None):
        self.cmd = cmd
        self._log = tempfile.NamedTemporaryFile(prefix="tandem-proc-", suffix=".log", delete=False)
        full_env = dict(os.environ)
        full_env.update({k: str(v) for k, v in (env or {}).items()})
        full_env.setdefault("PYTHONUNBUFFERED", "1")
        kw = {}
        if WIN:
            kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            kw["start_new_session"] = True
        self.p = subprocess.Popen(cmd, shell=isinstance(cmd, str), cwd=cwd, env=full_env,
                                  stdout=self._log, stderr=subprocess.STDOUT,
                                  stdin=subprocess.DEVNULL, **kw)
        with _lock:
            _registry.add(self)

    @property
    def pid(self):
        return self.p.pid

    def poll(self):
        return self.p.poll()

    def output(self, tail: int = 0) -> str:
        try:
            self._log.flush()
            with open(self._log.name, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            return ""
        return text[-tail:] if tail and len(text) > tail else text

    def kill(self) -> None:
        """Kill the process and everything it started. Safe to call twice."""
        if self.p.poll() is None:
            try:
                if WIN:
                    subprocess.run(["taskkill", "/PID", str(self.p.pid), "/T", "/F"],
                                   capture_output=True, timeout=15)
                else:
                    os.killpg(os.getpgid(self.p.pid), signal.SIGKILL)
            except Exception:
                pass
            try:
                self.p.kill()
            except Exception:
                pass
            try:
                self.p.wait(timeout=10)
            except Exception:
                pass
        with _lock:
            _registry.discard(self)

    def cleanup(self) -> None:
        self.kill()
        try:
            self._log.close()
            os.unlink(self._log.name)
        except OSError:
            pass


def start(cmd, cwd=None, env=None) -> Proc:
    return Proc(cmd, cwd, env)


def run(cmd, cwd=None, timeout: float = 180, should_stop: Optional[Callable[[], bool]] = None,
        env=None):
    """Run to completion. Returns (exit_code | None, output, status) with status in
    ok | timeout | stopped. A timeout or a stop kills the whole process tree."""
    pr = Proc(cmd, cwd, env)
    t0 = time.time()
    status = "ok"
    try:
        while pr.poll() is None:
            if should_stop and should_stop():
                status = "stopped"
                break
            if time.time() - t0 > timeout:
                status = "timeout"
                break
            time.sleep(0.05)
        if status != "ok":
            pr.kill()
        out = pr.output()
        code = pr.poll() if status == "ok" else None
        return code, out, status
    finally:
        pr.cleanup()


def kill_all() -> int:
    """Kill every tracked process tree (Stop button, app exit). Returns how many were alive."""
    with _lock:
        live = list(_registry)
    n = 0
    for pr in live:
        if pr.poll() is None:
            n += 1
        pr.kill()
    return n


def alive_count() -> int:
    with _lock:
        return sum(1 for pr in _registry if pr.poll() is None)


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def port_open(port: int, host: str = "127.0.0.1") -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


atexit.register(kill_all)
