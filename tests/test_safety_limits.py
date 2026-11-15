"""Safety limits pause and ask Continue / Stop; the plan is never silently truncated.
Run: python tests/test_safety_limits.py"""
import itertools
import json
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_core  # noqa: E402
import settings  # noqa: E402
from plan import Plan  # noqa: E402

S = settings.get()
assert S.safety() == {"max_steps": 60, "max_planner_calls": 25, "max_runtime_min": 45,
                      "max_consecutive_failures": 4}, S.safety()          # documented defaults


class UI:
    def __init__(self, answers=()):
        self.current_workspace_path = tempfile.mkdtemp()
        self.session_history, self.current_turns = [], []
        self._stop_requested = False
        self.planner_calls = 0
        self.verify_state, self.plan_brief, self.design_system = {}, {}, ""
        self.logs, self.asked, self.status = [], [], []
        self.answers = list(answers)
        self.running = True

    def log_terminal(self, m, tag="info"): self.logs.append(m)
    def log_ai_status(self, s, m=""): self.status.append((s, m))
    def log_ai_step(self, *a): pass
    def log_ai_result(self, *a): pass
    def log_tool_call(self, *a): pass
    def _show_diff(self, *a): pass
    def refresh_file_tree(self, *a): pass
    def _increment_tokens(self, n): pass
    def show_llm_error(self, d): pass
    def set_running(self, r): self.running = r
    def log_plan_change(self, k, t): pass
    def update_checklist(self, p): pass

    def ask_user(self, title, message, buttons):
        self.asked.append((title, message, list(buttons)))
        return self.answers.pop(0) if self.answers else buttons[-1]


def plan_of(n):
    return Plan.from_data({"complexity": "low", "reasoning": "r", "steps": [
        {"id": f"s{i}", "title": f"Step {i}", "instruction": f"do {i}",
         "depends_on": [f"s{i-1}"] if i > 1 else []} for i in range(1, n + 1)]})


WRITE = lambda n: json.dumps({"tool": "write_file", "path": f"f{n}.txt", "content": "hello " * 5})
DONE = json.dumps({"tool": "step_done", "message": "ok"})
BAD = json.dumps({"tool": "read_file", "path": "nope.txt"})
CONT = json.dumps({"ops": [{"op": "continue"}], "note": "n"})
FINAL = json.dumps({"ops": [{"op": "done", "summary": "ok"}], "note": "n"})


def script(coder, planner):
    def fake(role, prompt, notify=None, stop=None):
        q = coder if role == "coder" else planner
        if not q:
            return {"error": "script exhausted"}
        item = q.pop(0)
        return {"response": item, "eval_count": 1}
    agent_core.call_role = fake


def run(ui, plan):
    agent_core.agent_loop(ui, "g", "Write code", "m", plan, "", "m")


def limits(**kw):
    S.data["safety"] = dict(settings.DEFAULT_SAFETY)
    S.data["safety"].update(kw)
    S.data["replan_every_n"] = 99


# A. max steps: Stop pauses the run, remaining steps stay pending (not truncated)
limits(max_steps=2)
ui, plan = UI(["Stop"]), plan_of(4)
script([WRITE(1), DONE, WRITE(2), DONE, WRITE(3), DONE], [])
run(ui, plan)
assert ui.asked and ui.asked[0][0] == "Limit reached" and "Continue / Stop" in ui.asked[0][1]
assert ui.asked[0][2] == ["Continue", "Stop"]
c = plan.counts()
assert c["done"] == 2 and c["pending"] == 2, c                       # nothing dropped or hidden
assert ("Stopped" in [s for s, _ in ui.status]) and not ui.running

# B. max steps: Continue extends the limit by its base amount and the run finishes
limits(max_steps=2)
ui, plan = UI(["Continue"]), plan_of(4)
script([WRITE(1), DONE, WRITE(2), DONE, WRITE(3), DONE, WRITE(4), DONE], [FINAL])
run(ui, plan)
assert len(ui.asked) == 1 and plan.finished and plan.counts()["done"] == 4

# C. exactly at the limit is fine: 2 steps with max_steps=2 never asks
limits(max_steps=2)
ui, plan = UI(), plan_of(2)
script([WRITE(1), DONE, WRITE(2), DONE], [FINAL])
run(ui, plan)
assert not ui.asked and plan.finished

# D. max Planner calls: asked before the call that would exceed it
limits(max_planner_calls=1)
S.data["replan_every_n"] = 1
ui, plan = UI(["Stop"]), plan_of(3)
script([WRITE(1), DONE, WRITE(2), DONE, WRITE(3), DONE], [CONT, CONT, CONT])
run(ui, plan)
assert ui.asked and "Planner has been called" in ui.asked[0][1], ui.asked
assert ui.planner_calls == 1 and plan.counts()["pending"] >= 1

# E. max consecutive failures (steps): pauses after N failed steps in a row
limits(max_consecutive_failures=2)
ui, plan = UI(["Stop"]), plan_of(3)
script([BAD] * 40, [CONT] * 6)
run(ui, plan)
assert ui.asked and "steps in a row have failed" in ui.asked[0][1], ui.asked
assert plan.counts()["done"] == 0 and plan.counts()["pending"] + plan.counts()["failed"] == 3

# F. max runtime: fake clock jumps past the limit
limits(max_runtime_min=1)
ticks = itertools.count()
real_time = agent_core.time


class FakeTime:
    @staticmethod
    def time():
        n = next(ticks)
        return 1000.0 if n == 0 else 1000.0 + 600           # 10 minutes later after the first read


agent_core.time = FakeTime
ui, plan = UI(["Stop"]), plan_of(2)
script([WRITE(1), DONE] * 3, [FINAL])
run(ui, plan)
agent_core.time = real_time
assert ui.asked and "minutes" in ui.asked[0][1], ui.asked

# G. Stop button (user) also ends the run cleanly
limits()
ui, plan = UI(), plan_of(3)
ui._stop_requested = True
script([], [])
run(ui, plan)
assert ("Stopped" in [s for s, _ in ui.status]) and not ui.running and not ui.asked

print("safety limit tests passed")
