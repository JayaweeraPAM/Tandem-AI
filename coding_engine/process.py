"""Claude Code child processes: one per task, never two for the same task.

ClaudeProcess
  start()        Popen with an argv list, a controlled cwd and environment, no console window
  send(obj)      one stream-json line on stdin (user message, control response, interrupt)
  interrupt()    ask the CLI to stop the current turn (graceful cancel)
  terminate()    interrupt -> close stdin -> kill the whole process tree (node children included)
  readers        stdout -> NDJSONParser -> on_event ; stderr -> on_stderr ; exit -> on_exit(code)

The registry (RUNNING) refuses a second process for a running task id, and is mirrored to
running.json so a Tandem that crashed can find the orphans on the next start (recover_orphans):
they are stopped - not resumed silently - and their sessions are reported as resumable.
atexit kills whatever is still running when Tandem exits.
"""
from __future__ import annotations

import atexit
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .stream_parser import NDJSONParser

log = logging.getLogger("tandem.coding_engine.process")

RUNNING: Dict[str, "ClaudeProcess"] = {}
_reg_lock = threading.Lock()


class DuplicateTask(RuntimeError):
    pass


def registry_file() -> Path:
    from .cli import config_dir
    return config_dir() / "running.json"


def _save_registry() -> None:
    try:
        data = {tid: {"pid": p.pid, "create_time": p.create_time, "session_id": p.session_id,
                      "workspace": p.cwd, "started": p.started}
                for tid, p in RUNNING.items() if p.alive()}
        f = registry_file()
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, f)
    except OSError as e:
        log.debug("registry not saved: %s", e)


def kill_tree(pid: int, timeout: float = 5.0) -> None:
    """The CLI starts node, shells, dev servers...: stop all of them, children first."""
    try:
        import psutil
        try:
            root = psutil.Process(pid)
        except psutil.NoSuchProcess:
            return
        procs = root.children(recursive=True) + [root]
        for p in procs:
            try:
                p.kill()
            except psutil.NoSuchProcess:
                pass
        psutil.wait_procs(procs, timeout=timeout)
    except ImportError:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True, timeout=timeout)
        else:
            try:
                os.kill(pid, 9)
            except OSError:
                pass


#: set in the CLI's environment and inherited by everything it starts, also by a server whose shell is gone
RUN_MARK = "TANDEM_RUN_ID"
#: background work worth waiting for after the CLI reported its result
# (real commands only: the workspace itself is called "AI Agent Builds/build-2026...")
_FINITE_RX = re.compile(r"""\b(?:npm|npm-cli|pnpm|yarn|bun|pip3?|uv|cargo|go)(?:\.\w+)?["']?\s+(?:run\s+|pip\s+)?"""
                        r"(?:install|i|ci|add|build|test|sync)\b|\b(?:vite|next|tsc|webpack)(?:\.\w+)?[\"']?\s+build\b|"
                        r"\bpytest\b|\bgit\s+(?:clone|pull|fetch)\b", re.I)


def stop_servers(run_id: str) -> List[str]:
    """End the processes of this run that listen on a port (dev servers the coder left behind). Only processes
    carrying this run's mark are touched. Returns ["python.exe on port 8765", ...]."""
    if not run_id:
        return []
    try:
        import psutil
        ports: Dict[int, int] = {}
        for c in psutil.net_connections("tcp"):
            if c.status == psutil.CONN_LISTEN and c.pid and c.pid != os.getpid():
                ports.setdefault(c.pid, c.laddr.port)
    except Exception as e:
        log.debug("could not list servers: %s", e)
        return []
    out = []
    for pid, port in ports.items():
        try:
            p = psutil.Process(pid)
            if p.environ().get(RUN_MARK) != run_id or "claude" in p.name().lower():
                continue
            name = p.name()
            kill_tree(pid)
            out.append(f"{name} on port {port}")
        except Exception:                            # gone, or not ours to read
            continue
    return out


def finite_work(pid: int) -> bool:
    """The CLI still runs something that ends by itself (npm install, a build, tests)."""
    try:
        import psutil
        for c in psutil.Process(pid).children(recursive=True):
            try:
                if _FINITE_RX.search(" ".join(c.cmdline())):
                    return True
            except psutil.Error:
                continue
    except Exception:
        pass
    return False


class ClaudeProcess:
    def __init__(self, task_id: str, argv: List[str], cwd: str, env: Dict[str, str], session_id: str,
                 on_event: Callable[[dict], None], on_stderr: Callable[[str], None],
                 on_exit: Callable[[int], None]):
        self.task_id, self.argv, self.cwd, self.env, self.session_id = task_id, argv, cwd, env, session_id
        self.on_event, self.on_stderr, self.on_exit = on_event, on_stderr, on_exit
        self.proc: Optional[subprocess.Popen] = None
        self.pid = 0
        self.create_time = 0.0
        self.started = 0.0
        self.last_output = 0.0
        self.exit_code: Optional[int] = None
        self.stderr_tail: List[str] = []
        self.parser = NDJSONParser()
        self._wlock = threading.Lock()
        self._done = threading.Event()
        self._readers: List[threading.Thread] = []

    # -- lifecycle -------------------------------------------------------------------------------
    def start(self) -> "ClaudeProcess":
        with _reg_lock:
            cur = RUNNING.get(self.task_id)
            if cur is not None and cur.alive():
                raise DuplicateTask(f"task {self.task_id} already has a running Claude Code process "
                                    f"(PID {cur.pid})")
            flags = 0
            if os.name == "nt":
                flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
            self.proc = subprocess.Popen(self.argv, cwd=self.cwd, env=self.env, stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=flags,
                                         bufsize=0, close_fds=True)
            self.pid = self.proc.pid
            self.started = self.last_output = time.time()
            try:
                import psutil
                self.create_time = psutil.Process(self.pid).create_time()
            except Exception:
                self.create_time = 0.0
            RUNNING[self.task_id] = self
            _save_registry()
        for target in (self._read_stdout, self._read_stderr):
            t = threading.Thread(target=target, daemon=True, name=f"cc-{target.__name__}-{self.task_id}")
            t.start()
            self._readers.append(t)
        threading.Thread(target=self._wait, daemon=True, name=f"cc-wait-{self.task_id}").start()
        return self

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def send(self, obj: dict) -> bool:
        if not self.alive() or self.proc.stdin is None:
            return False
        data = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        with self._wlock:
            try:
                self.proc.stdin.write(data)
                self.proc.stdin.flush()
                return True
            except (OSError, ValueError):
                return False

    def close_stdin(self) -> None:
        with self._wlock:
            try:
                if self.proc and self.proc.stdin:
                    self.proc.stdin.close()
            except OSError:
                pass

    def interrupt(self) -> bool:
        return self.send({"type": "control_request", "request_id": f"int_{int(time.time() * 1000)}",
                          "request": {"subtype": "interrupt"}})

    def terminate(self, grace: float = 5.0) -> None:
        """Cancel: a graceful interrupt first, then the whole tree is killed."""
        if not self.alive():
            return
        self.interrupt()
        if self._done.wait(grace / 2):
            return
        self.close_stdin()
        if self._done.wait(grace / 2):
            return
        kill_tree(self.pid)
        self._done.wait(3)

    def wait(self, timeout: Optional[float] = None) -> Optional[int]:
        self._done.wait(timeout)
        return self.exit_code

    # -- readers ---------------------------------------------------------------------------------
    def _read_stdout(self) -> None:
        out = self.proc.stdout
        try:
            while True:
                chunk = out.read1(65536) if hasattr(out, "read1") else out.read(65536)
                if not chunk:
                    break
                self.last_output = time.time()
                for ev in self.parser.feed(chunk):
                    self._deliver(ev)
        except (OSError, ValueError) as e:
            self._deliver({"type": "_malformed", "raw": "", "error": f"stdout read failed: {e}"})
        for ev in self.parser.close():
            self._deliver(ev)

    def _deliver(self, ev: dict) -> None:
        try:
            self.on_event(ev)
        except Exception as e:                       # the consumer must not kill the reader
            log.exception("event handler failed: %s", e)

    def _read_stderr(self) -> None:
        for raw in iter(self.proc.stderr.readline, b""):
            line = raw.decode("utf-8", "replace").rstrip()
            if not line:
                continue
            self.stderr_tail = (self.stderr_tail + [line])[-60:]
            try:
                self.on_stderr(line)
            except Exception:
                pass

    def _wait(self) -> None:
        code = self.proc.wait()
        for t in self._readers:
            t.join(timeout=10)                       # every buffered event is delivered before on_exit
        self.exit_code = code
        with _reg_lock:
            if RUNNING.get(self.task_id) is self:
                RUNNING.pop(self.task_id, None)
            _save_registry()
        self._done.set()
        try:
            self.on_exit(code)
        except Exception as e:
            log.exception("exit handler failed: %s", e)


def recover_orphans() -> List[dict]:
    """Processes a previous (crashed) Tandem left running. They cannot be re-attached (their pipes are
    gone), so they are stopped; their session ids are returned so the user can resume them on purpose."""
    found = []
    try:
        data = json.loads(registry_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return found
    try:
        import psutil
    except ImportError:
        psutil = None
    for tid, info in (data or {}).items():
        if tid in RUNNING:
            continue
        alive = False
        if psutil is not None:
            try:
                p = psutil.Process(int(info.get("pid") or 0))
                alive = abs(p.create_time() - float(info.get("create_time") or 0)) < 2 and \
                    "claude" in p.name().lower()
            except Exception:
                alive = False
        if alive:
            kill_tree(int(info["pid"]))
        found.append({"task_id": tid, "session_id": info.get("session_id"), "workspace": info.get("workspace"),
                      "was_running": alive})
    try:
        registry_file().write_text("{}", encoding="utf-8")
    except OSError:
        pass
    return found


def _cleanup_at_exit() -> None:
    for p in list(RUNNING.values()):
        try:
            kill_tree(p.pid, timeout=3)
        except Exception:
            pass
    RUNNING.clear()
    try:
        registry_file().write_text("{}", encoding="utf-8")
    except Exception:
        pass


atexit.register(_cleanup_at_exit)
