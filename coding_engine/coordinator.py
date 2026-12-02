"""The Local Agent's task coordinator: picks the execution backend for a task and drives it through the
ExecutionBackend interface only (it does not know how either backend works).

    backend = coordinator.selected()            # from Settings > Local Coding Engine (or a per-task override)
    task_id = coordinator.start(ui, goal, goal_type, hints, backend=None)
    coordinator.stop()

The built-in agent is always available as the fallback: when Claude Code is selected but cannot run (not
installed, proxy or upstream down) the task fails with that reason and the user can switch back - nothing
is migrated or re-run behind their back.
"""
from __future__ import annotations

import threading
from typing import Dict, Optional

from .base import TERMINAL, BackendError, ExecutionBackend, TaskSpec
from .builtin_backend import BuiltInAgentBackend
from .claude_code_backend import ClaudeCodeBackend

BACKENDS = {"builtin": "Built-in Agent", "claude_code": "Claude Code CLI"}


class TaskCoordinator:
    def __init__(self):
        self.backends: Dict[str, ExecutionBackend] = {"builtin": BuiltInAgentBackend(),
                                                      "claude_code": ClaudeCodeBackend()}
        self.current: Optional[tuple] = None          # (backend name, task id)
        self._lock = threading.Lock()

    @staticmethod
    def selected() -> str:
        import settings as _settings
        b = _settings.get().coding_engine().get("backend", "builtin")
        return b if b in BACKENDS else "builtin"

    def backend(self, name: str) -> ExecutionBackend:
        if name not in self.backends:
            raise BackendError("unknown_backend", f"unknown execution backend '{name}'")
        return self.backends[name]

    def start(self, ui, goal: str, goal_type: str = "Write code", hints: str = "",
              backend: Optional[str] = None) -> tuple:
        name = backend or self.selected()
        be = self.backend(name)
        spec = TaskSpec(goal=goal, workspace=getattr(ui, "current_workspace_path", ""), goal_type=goal_type,
                        hints=hints, ui=ui)
        with self._lock:
            task_id = be.start_task(spec)
            self.current = (name, task_id)
        if name != "builtin":
            threading.Thread(target=self._follow, args=(be, task_id, ui), daemon=True).start()
        return name, task_id

    def _follow(self, be: ExecutionBackend, task_id: str, ui) -> None:
        """Claude Code tasks: when the task ends, the UI's run state ends with it."""
        rec = be.tasks[task_id]
        rec.done.wait()
        st = rec.status()
        status = {"completed": "Done", "completed_with_issues": "Done with issues", "failed": "Failed",
                  "cancelled": "Stopped"}.get(st["state"], st["state"])
        try:
            ui.log_ai_status(status, st.get("detail", "")[:300])
            ui.set_running(False)
        except Exception:
            pass

    def stop(self) -> Optional[dict]:
        cur = self.current
        if not cur:
            return None
        name, task_id = cur
        be = self.backends[name]
        try:
            if be.get_status(task_id)["state"] in TERMINAL:
                return None
            return be.stop_task(task_id)
        except BackendError:
            return None

    def status(self) -> Optional[dict]:
        cur = self.current
        if not cur:
            return None
        name, task_id = cur
        be = self.backends[name]
        out = be.get_status(task_id)
        out["metrics"] = be.get_metrics(task_id)
        out["result"] = getattr(be.tasks.get(task_id), "result", {}) if hasattr(be, "tasks") else {}
        return out

    def resume(self, ui, prompt: str) -> tuple:
        cur = self.current
        if not cur or cur[0] != "claude_code":
            raise BackendError("unsupported", "There is no Claude Code session to resume.")
        be = self.backends["claude_code"]
        task_id = be.resume_session(cur[1], prompt)
        self.current = ("claude_code", task_id)
        threading.Thread(target=self._follow, args=(be, task_id, ui), daemon=True).start()
        return "claude_code", task_id


coordinator = TaskCoordinator()
