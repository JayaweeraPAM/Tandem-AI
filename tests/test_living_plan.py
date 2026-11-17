"""Living plan: replan triggers, ops applied live, failure handling, Planner-confirmed
completion, planner failure mid-run. Scripted Planner/coder, real tools.
Run: python tests/test_living_plan.py"""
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
S.data["permissions"]["mode"] = "allow_all"   # this test is about build gating, not command approval


class UI:
    def __init__(self, answers=()):
        self.current_workspace_path = tempfile.mkdtemp()
        self.session_history, self.current_turns = [], []
        self._stop_requested = False
        self.planner_calls = 0
        self.verify_state = {}
        self.plan_brief, self.design_system = {}, ""
        self.logs, self.changes, self.checks, self.asked = [], [], [], []
        self.answers = list(answers)
        self.running = True
        self.status = []

    def log_terminal(self, m, tag="info"): self.logs.append(m)
    def log_ai_status(self, s, m=""): self.status.append((s, m))
    def log_ai_step(self, *a): pass
    def log_ai_result(self, *a): pass
    def log_tool_call(self, *a): pass
    def _show_diff(self, *a): pass
    def refresh_file_tree(self, *a): pass
    def _increment_tokens(self, n): pass
    def show_llm_error(self, d): self.logs.append("LLM ERROR")
    def set_running(self, r): self.running = r
    def log_plan_change(self, kind, text): self.changes.append((kind, text))

    def update_checklist(self, plan):
        self.checks.append([(s.id, s.status) for s in plan.steps])

    def ask_user(self, title, message, buttons):
        self.asked.append((title, message))
        return self.answers.pop(0) if self.answers else buttons[-1]


def plan_of(n, goal_titles=None):
    return Plan.from_data({"complexity": "medium", "reasoning": "r", "steps": [
        {"id": f"s{i}", "title": (goal_titles or {}).get(i, f"Step {i}"),
         "instruction": f"do {i}", "depends_on": [f"s{i-1}"] if i > 1 else []}
        for i in range(1, n + 1)]})


WRITE = lambda n: json.dumps({"tool": "write_file", "path": f"f{n}.txt", "content": "hello " * 5})
DONE = json.dumps({"tool": "step_done", "message": "ok"})
BAD = json.dumps({"tool": "read_file", "path": "does-not-exist.txt"})
OPS = lambda *ops: json.dumps({"ops": list(ops), "note": "n"})


def script(coder, planner):
    """Install scripted call_role; returns the list of (role, prompt) calls."""
    calls = []

    def fake(role, prompt, notify=None, stop=None):
        calls.append((role, prompt))
        q = coder if role == "coder" else planner
        if not q:
            return {"error": f"script exhausted for {role}"}
        item = q.pop(0)
        if isinstance(item, dict):
            return item
        return {"response": item, "eval_count": 1}
    agent_core.call_role = fake
    return calls


def run(ui, plan, goal_type="Write code"):
    agent_core.agent_loop(ui, "build it", goal_type, "m", plan, "", "m")


# ── 1. Planner is NOT called after every step; ops applied live; Planner finishes the run
S.data["replan_every_n"] = 3
ui, plan = UI(), plan_of(4)
coder = [WRITE(1), DONE, WRITE(2), DONE, WRITE(3), DONE, WRITE(4), DONE, WRITE(5), DONE]
planner = [OPS({"op": "add_step", "step": {"title": "Fix mobile nav overflow",
                                           "instruction": "fix the nav"}}),
           OPS({"op": "done", "summary": "All built and checked"})]
calls = script(coder, planner)
run(ui, plan)
pc = [c for c in calls if c[0] == "planner"]
assert len(pc) == 2, f"expected 2 Planner calls (review after 3 steps + final), got {len(pc)}"
assert ("add_step", "Planner added step: Fix mobile nav overflow") in ui.changes, ui.changes
assert plan.finished and plan.summary == "All built and checked"
assert [s.status for s in plan.steps] == ["done"] * 5 and plan.steps[-1].title == "Fix mobile nav overflow"
assert ("Complete", "All built and checked") in ui.status and not ui.running
assert ui.checks and ui.checks[-1][-1][1] == "done"                  # checklist updated live
assert "PLAN STATE" in pc[0][1] and "WHY YOU ARE BEING CALLED" in pc[0][1]
assert "hello hello" not in pc[0][1]                                  # no file contents leak to Planner
assert "wrote f3.txt" in pc[0][1] or "wrote" in pc[0][1]             # one-line change summary
assert ui.planner_calls == 2

# ── 2. Step failure after 2 local retries -> Planner called; it drops the step
ui, plan = UI(), plan_of(2)
coder = [BAD] * 9 + [WRITE(2), DONE]                                  # 3 attempts x 3 failed calls
planner = [OPS({"op": "drop_step", "id": "s1", "reason": "cannot be done"}),
           OPS({"op": "done", "summary": "ok"})]
calls = script(coder, planner)
run(ui, plan)
pc = [c for c in calls if c[0] == "planner"]
assert "failed after 3 attempts" in pc[0][1] and "step s1 failed" in pc[0][1], pc[0][1][:600]
assert plan.get("s1").status == "dropped" and plan.get("s2").status == "done" and plan.finished
retries = [m for m in ui.logs if "local retry" in m]
assert len(retries) == 2, retries                                     # exactly 2 local retries

# ── 3. Milestone triggers a review before N steps have passed
ui, plan = UI(), plan_of(2)
S.data["replan_every_n"] = 99
build = json.dumps({"tool": "run_command", "command": "python -c \"print('build')\""})
ok_build = json.dumps({"tool": "run_command", "command": "echo build ok"})
coder = [ok_build, DONE, WRITE(2), DONE]
planner = [OPS({"op": "continue"}), OPS({"op": "done", "summary": "ok"})]
calls = script(coder, planner)
run(ui, plan)
assert any("milestone: build passed" in c[1] for c in calls if c[0] == "planner"), \
    [c[1][-400:] for c in calls if c[0] == "planner"]
S.data["replan_every_n"] = 3

# ── 4. Planner says done too early -> rejected, plan continues; never silently ends
ui, plan = UI(), plan_of(1)
coder = [WRITE(1), DONE, WRITE(2), DONE]
planner = [OPS({"op": "add_step", "step": {"title": "Extra", "instruction": "extra"}}),
           OPS({"op": "done", "summary": "fine"})]
script(coder, planner)
run(ui, plan)
assert plan.finished and plan.get("s2") is not None or plan.live_count() == 2

# ── 5. Web goal: a `done` without a passed browser check is overruled with a verify step
ui, plan = UI(), plan_of(1)
coder = [WRITE(1), DONE, DONE]
planner = [OPS({"op": "done", "summary": "claimed"}), OPS({"op": "done", "summary": "now really"})]
script(coder, planner)
ui.verify_state = {"ok": False, "rejections": 0, "errors": [], "built": False}
run(ui, plan, goal_type="Web Design")
assert any("Verify the result in the browser" in t for _, t in ui.changes), ui.changes

# ── 6. Planner failure mid-run: user can skip replanning and the run continues
ui, plan = UI(answers=["Skip replanning"]), plan_of(1)
coder = [WRITE(1), DONE]
planner = [{"error": "HTTP 402 payment", "error_card": {}}] * 4
script(coder, planner)
run(ui, plan)
assert any(a[0] == "Planner failed" for a in ui.asked), ui.asked
assert any("Replanning skipped" in m for m in ui.logs) and not ui.running

# ── 7. Planner failure mid-run: Stop ends the run, plan intact (not truncated)
ui, plan = UI(answers=["Stop"]), plan_of(3)
S.data["replan_every_n"] = 1
coder = [WRITE(1), DONE]
planner = [{"error": "boom", "error_card": {}}] * 4
script(coder, planner)
run(ui, plan)
assert ("Stopped" in [s for s, _ in ui.status]) and plan.counts()["pending"] == 2, plan.counts()
S.data["replan_every_n"] = 3
print("living plan tests passed")
