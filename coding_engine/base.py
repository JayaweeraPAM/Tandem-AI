"""The execution backend interface the Local Agent coordinator talks to.

    start_task(spec)          -> task id (returns at once; work happens on a worker thread)
    stream_events(task_id)    -> iterator of TaskEvent dicts, in order, until the task ends
    stop_task(task_id)        -> cancel (graceful first, then forced)
    resume_session(task_id, prompt) -> continue a finished/stopped task's session where supported
    get_status(task_id)       -> {'state', 'detail', ...}
    get_metrics(task_id)      -> durations, tokens (only what was reported), tool counts

States: pending -> preflight -> running -> validating -> completed | completed_with_issues | failed |
cancelled. A backend never reports `completed` just because a process exited with 0: completion means
the validation step looked at the workspace (files, tests) and found it in order.
"""
from __future__ import annotations

import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Dict, Iterator, Optional

TERMINAL = ("completed", "completed_with_issues", "failed", "cancelled")


@dataclass
class TaskSpec:
    goal: str
    workspace: str
    goal_type: str = "Write code"
    hints: str = ""
    ui: object = None                       # the engine's UI delegate (WebDelegate / Tk window)
    task_id: str = field(default_factory=lambda: "task_" + uuid.uuid4().hex[:12])


class BackendError(RuntimeError):
    """A preflight or runtime failure with a user-facing message. kind names the condition."""

    def __init__(self, kind: str, message: str, hint: str = ""):
        super().__init__(message)
        self.kind, self.message, self.hint = kind, message, hint


class TaskRecord:
    """State + an ordered event queue for one task (thread-safe)."""

    def __init__(self, spec: TaskSpec, backend: str):
        self.spec = spec
        self.backend = backend
        self.state = "pending"
        self.detail = ""
        self.started = time.time()
        self.ended: Optional[float] = None
        self.metrics: Dict = {}
        self.result: Dict = {}
        self.session_id = ""
        self._q: "queue.Queue[dict]" = queue.Queue()
        self._lock = threading.Lock()
        self.done = threading.Event()

    def emit(self, kind: str, **data) -> dict:
        ev = {"t": time.time(), "task_id": self.spec.task_id, "backend": self.backend, "kind": kind, **data}
        self._q.put(ev)
        return ev

    def set_state(self, state: str, detail: str = "") -> None:
        with self._lock:
            self.state, self.detail = state, detail
            if state in TERMINAL:
                self.ended = time.time()
        self.emit("state", state=state, detail=detail)
        if state in TERMINAL:
            self.done.set()
            self._q.put({"kind": "_end"})

    def events(self, timeout: Optional[float] = None) -> Iterator[dict]:
        while True:
            try:
                ev = self._q.get(timeout=timeout)
            except queue.Empty:
                return
            if ev.get("kind") == "_end":
                return
            yield ev

    def status(self) -> dict:
        with self._lock:
            return {"task_id": self.spec.task_id, "backend": self.backend, "state": self.state,
                    "detail": self.detail, "session_id": self.session_id, "started": self.started,
                    "ended": self.ended, "running": self.state not in TERMINAL}


class ExecutionBackend:
    name = "base"
    label = "Execution backend"

    def __init__(self):
        self.tasks: Dict[str, TaskRecord] = {}

    def _rec(self, task_id: str) -> TaskRecord:
        rec = self.tasks.get(task_id)
        if rec is None:
            raise BackendError("unknown_task", f"no task {task_id} in the {self.label} backend")
        return rec

    def available(self) -> dict:                 # {'ok': bool, 'message': str}
        return {"ok": True, "message": ""}

    def start_task(self, spec: TaskSpec) -> str:
        raise NotImplementedError

    def stream_events(self, task_id: str, timeout: Optional[float] = None) -> Iterator[dict]:
        return self._rec(task_id).events(timeout)

    def stop_task(self, task_id: str) -> dict:
        raise NotImplementedError

    def resume_session(self, task_id: str, prompt: str) -> str:
        raise BackendError("unsupported", f"the {self.label} cannot resume a session")

    def get_status(self, task_id: str) -> dict:
        return self._rec(task_id).status()

    def get_metrics(self, task_id: str) -> dict:
        rec = self._rec(task_id)
        m = dict(rec.metrics)
        m["elapsed_s"] = round((rec.ended or time.time()) - rec.started, 1)
        return m
