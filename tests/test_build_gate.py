"""With React Bits in play the Planner cannot finish until `npm run build` has passed."""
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
agent_core.agent_loop(ui, "coffee landing page", "Write code", "m", plan, "", "m")
assert any("Build the project" in t for _, t in ui.changes), ui.changes
assert plan.finished and plan.summary == "built" and ui.verify_state.get("built") is True
assert ("Complete", "built") in ui.status
print("build gate test passed")
