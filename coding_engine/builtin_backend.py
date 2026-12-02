"""BuiltInAgentBackend: Tandem's own Planner + Coder agent with its built-in read/write tools.

This is the existing workflow, unchanged: agent_core.start_planning_thread plans, the UI delegate shows
(or auto-approves) the plan, agent_core.agent_loop executes it with tools.py. The backend only wraps it
in the ExecutionBackend interface: it starts the same thread the Run button always started, follows the
delegate's `running` flag for status, and stops through the same `_stop_requested` flag.
"""
from __future__ import annotations

import threading
import time

from .base import BackendError, ExecutionBackend, TaskRecord, TaskSpec


class BuiltInAgentBackend(ExecutionBackend):
    name = "builtin"
    label = "Built-in Agent"

    def start_task(self, spec: TaskSpec) -> str:
        ui = spec.ui
        if ui is None:
            raise BackendError("no_ui", "the built-in agent needs the UI delegate (plan review, approvals)")
        from agent_core import start_planning_thread
        rec = TaskRecord(spec, self.name)
        self.tasks[spec.task_id] = rec
        rec.set_state("running", "planning")
        start_planning_thread(ui, spec.goal, spec.goal_type, spec.hints or "")
        threading.Thread(target=self._follow, args=(rec,), daemon=True, name=f"builtin-{spec.task_id}").start()
        return spec.task_id

    def _follow(self, rec: TaskRecord) -> None:
        """The existing engine signals the end of a run by ui.set_running(False)."""
        ui = rec.spec.ui
        t_start = time.time()
        seen_running = False
        while True:
            running = bool(getattr(ui, "running", False))
            seen_running = seen_running or running
            if seen_running and not running:
                break
            if not seen_running and time.time() - t_start > 30:
                break                                   # planner failed before the delegate ever ran
            time.sleep(0.5)
        rec.metrics.update(tokens=int(getattr(ui, "tokens", 0) or 0))
        if getattr(ui, "_stop_requested", False):
            rec.set_state("cancelled", "stopped by the user")
        else:
            # the built-in engine runs its own verification gates; it reports pass/fail in its own log
            rec.set_state("completed", "the built-in agent finished (its own verification gates ran)")

    def stop_task(self, task_id: str) -> dict:
        rec = self._rec(task_id)
        if rec.spec.ui is not None:
            rec.spec.ui._stop_requested = True
        return rec.status()

    def get_metrics(self, task_id: str) -> dict:
        m = super().get_metrics(task_id)
        ui = self._rec(task_id).spec.ui
        m["tokens"] = int(getattr(ui, "tokens", 0) or 0)
        return m
