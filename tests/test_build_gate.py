"""A framework project cannot finish until the ENGINE's build has passed.

The Coder is never sent to run `npm run build` itself: the engine runs it (buildcheck) and the
Reviewer diagnoses the compiler output, so a model can no longer report a build it never ran.
"""
import json
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_core  # noqa: E402
from plan import Plan  # noqa: E402


class UI:
    def __init__(self):
        self.current_workspace_path = tempfile.mkdtemp()
        self.session_history, self.current_turns = [], []
        self._stop_requested = False
        self.planner_calls = 0
        self.verify_state, self.plan_brief, self.design_system = {}, {}, ""
        self.design_ctx = {"use_rb": True, "use_skill": False, "budget": {"min": 0, "max": 10, "max_heavy": 2}}
        self.changes, self.status = [], []

    def log_terminal(self, m, tag="info"): pass
    def log_ai_status(self, s, m=""): self.status.append((s, m))
    def log_ai_step(self, *a): pass
    def log_ai_result(self, *a): pass
    def log_tool_call(self, *a): pass
    def _show_diff(self, *a): pass
    def refresh_file_tree(self, *a): pass
    def _increment_tokens(self, n): pass
    def show_llm_error(self, d): pass
    def set_running(self, r): pass
    def log_plan_change(self, k, t): self.changes.append((k, t))
    def update_checklist(self, p): pass
    def ask_user(self, t, m, b): return b[-1]


ws_pkg = None   # set below, once the UI's workspace exists

plan = Plan.from_data({"complexity": "low", "reasoning": "r",
                       "steps": [{"id": "s1", "title": "Page", "instruction": "write it"}]})
plan.sections = [{"name": "hero", "components": ["SplitText"]}]
done = json.dumps({"tool": "step_done", "message": "ok"})
build = json.dumps({"tool": "run_command", "command": "echo build ok"})
ops = lambda *o: json.dumps({"ops": list(o), "note": "n"})
coder = [done, build, done]
planner = [ops({"op": "done", "summary": "too early"}), ops({"op": "done", "summary": "built"})]


def fake(role, prompt, notify=None, stop=None):
    return {"response": (coder if role == "coder" else planner).pop(0), "eval_count": 1}


agent_core.call_role = fake
ui = UI()
# a real framework project: package.json with a build script is what makes the build the gate
open(os.path.join(ui.current_workspace_path, "package.json"), "w").write(
    '{"scripts": {"build": "vite build", "dev": "vite"}}')

builds = []


def engine_build(u, ws):          # stands in for npm install + npm run build
    builds.append(ws)
    u.verify_state["built"] = True
    return []


agent_core._engine_build = engine_build
agent_core._run_verify_step = lambda u, g, gt, pl, st_, s2: (
    engine_build(u, u.current_workspace_path) or
    {"ok": True, "message": "engine verification passed", "tail": [], "written": [],
     "milestone": "browser check passed"})

agent_core.agent_loop(ui, "coffee landing page", "Write code", "m", plan, "", "m")
added = [t for _, t in ui.changes if t.startswith("Planner added step")]
# The ENGINE builds and checks the page, so the gate adds its own verify step and NEVER a coder step
# that tells the model to run `npm run build` itself (it reported success it had not earned).
assert added and all("Verify the result in the browser" in t for t in added), ui.changes
assert not any("Build the project" in t for _, t in ui.changes), ui.changes
assert builds, "the engine must have run the build itself"
assert plan.finished and plan.summary == "built" and ui.verify_state.get("built") is True
assert ("Complete", "built") in ui.status
print("build gate test passed")
