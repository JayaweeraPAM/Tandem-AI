"""Hooks with real scripts: block (exit 2), context, JSON decisions, warnings, timeouts that never hang, fail-closed,
folder trust for project hooks, matchers, and the events wired into tools and planning.
Run: python tests/test_hooks.py"""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["APPDATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import hooks  # noqa: E402
import settings  # noqa: E402
import tools  # noqa: E402

ws = Path(tempfile.mkdtemp())
(ws / "index.html").write_text("<!DOCTYPE html><html><body><h1>Hi</h1></body></html>\n", encoding="utf-8")
bin_ = Path(tempfile.mkdtemp())
PY = sys.executable


def script(name, body):
    p = bin_ / name
    p.write_text(body, encoding="utf-8")
    return f'"{PY}" "{p}"'


BLOCK = script("block.py", "import sys,json\nd=json.load(sys.stdin)\nprint('no '+d['tool']+' here', file=sys.stderr)\nsys.exit(2)\n")
CONTEXT = script("ctx.py", "import sys,json\nd=json.load(sys.stdin)\nprint(json.dumps({'context':'saw '+d['event']}))\n")
PLAIN = script("plain.py", "print('remember: tabs not spaces')\n")
DECIDE = script("decide.py", "import json\nprint(json.dumps({'decision':'block','reason':'policy says no'}))\n")
CRASH = script("crash.py", "import sys\nprint('boom', file=sys.stderr)\nsys.exit(1)\n")
SLEEP = script("sleep.py", "import time\ntime.sleep(30)\n")
RECORD = script("record.py", f"import sys,json\nd=json.load(sys.stdin)\nopen(r'{bin_ / 'seen.jsonl'}','a').write(json.dumps(d)+'\\n')\n")


def set_user_hooks(h):
    settings.get().data["hooks"] = h


class UI:
    def __init__(self, answer="Trust this folder"):
        self.current_workspace_path, self.logs, self.asked, self.answer = str(ws), [], [], answer
        self.verified_files, self.written_files = set(), {}

    def log_terminal(self, m, tag="info"):
        self.logs.append(m)

    def log_tool_call(self, *a):
        pass

    def _show_diff(self, *a):
        pass

    def refresh_file_tree(self, *a):
        pass

    def ask_user(self, title, msg, buttons, timeout=None):
        self.asked.append(title)
        return self.answer


def call(ui, **c):
    return tools.execute_tool(json.dumps(c), ui)


W = str(ws)
# ── exit 2 blocks a PreToolUse; matcher + if narrow it ───────────────────────────────────────────────────────────
set_user_hooks({"PreToolUse": [{"matcher": "read_file", "hooks": [{"type": "command", "command": BLOCK}]}]})
r = call(UI(), tool="read_file", path="index.html")
assert r.startswith("Refused to run read_file: a PreToolUse hook blocked it: no read_file here"), r
set_user_hooks({"PreToolUse": [{"matcher": "Bash", "if": "Bash(rm *)", "hooks": [{"command": BLOCK}]}]})
assert "Hi" in call(UI(), tool="read_file", path="index.html")                       # matcher: Bash only
assert hooks.fire("PreToolUse", W, {"tool": "run_command", "tool_input": {"command": "rm -rf build"}}).blocked
assert not hooks.fire("PreToolUse", W, {"tool": "run_command", "tool_input": {"command": "npm test"}}).blocked
set_user_hooks({"PreToolUse": [{"matcher": "^(read|write)_file$", "hooks": [{"command": BLOCK}]}]})   # regex
assert hooks.fire("PreToolUse", W, {"tool": "write_file"}).blocked and not hooks.fire("PreToolUse", W, {"tool": "grep"}).blocked

# ── context: JSON or plain stdout; PostToolUse feedback reaches the model ───────────────────────────────────────
set_user_hooks({"PostToolUse": [{"hooks": [{"command": CONTEXT}]}]})
r = call(UI(), tool="read_file", path="index.html")
assert "Hi" in r and "[hook feedback] saw PostToolUse" in r, r
set_user_hooks({"UserPromptSubmit": [{"hooks": [{"command": PLAIN}]}]})
out = hooks.fire("UserPromptSubmit", W, {"goal": "x"})
assert out.context_text() == "remember: tabs not spaces" and not out.blocked

# ── a JSON decision blocks; a crash only warns; the payload is complete ─────────────────────────────────────────
set_user_hooks({"PreToolUse": [{"hooks": [{"command": DECIDE}]}]})
o = hooks.fire("PreToolUse", W, {"tool": "edit_file"})
assert o.blocked and o.reason == "policy says no"
set_user_hooks({"PreToolUse": [{"hooks": [{"command": CRASH}]}]})
o = hooks.fire("PreToolUse", W, {"tool": "edit_file"})
assert not o.blocked and o.warnings and "exited 1: boom" in o.warnings[0]
set_user_hooks({"PreToolUse": [{"hooks": [{"command": RECORD}]}]})
hooks.fire("PreToolUse", W, {"tool": "run_command", "tool_input": {"command": "npm test"}, "goal": "g"})
seen = json.loads((bin_ / "seen.jsonl").read_text(encoding="utf-8").splitlines()[-1])
assert seen["event"] == "PreToolUse" and seen["tool"] == "run_command" and seen["cwd"] == W
assert seen["tool_input"] == {"command": "npm test"} and seen["goal"] == "g"

# ── timeouts never hang; onFailure:block fails closed ───────────────────────────────────────────────────────────
set_user_hooks({"PreToolUse": [{"hooks": [{"command": SLEEP, "timeout": 2}]}]})
t0 = time.time()
o = hooks.fire("PreToolUse", W, {"tool": "edit_file"})
assert time.time() - t0 < 12 and not o.blocked and "timed out after 2s" in o.warnings[0], (time.time() - t0, o)
set_user_hooks({"PreToolUse": [{"hooks": [{"command": SLEEP, "timeout": 2, "onFailure": "block"}]}]})
o = hooks.fire("PreToolUse", W, {"tool": "edit_file"})
assert o.blocked and "set to block on failure" in o.reason
assert not hooks.fire("PostToolUse", W, {"tool": "x"}).blocked                      # non-blocking event

# ── project hooks run only in a trusted folder ───────────────────────────────────────────────────────────────────
set_user_hooks({})
(ws / ".tandem").mkdir(exist_ok=True)
(ws / ".tandem" / "settings.json").write_text(json.dumps(
    {"hooks": {"PreToolUse": [{"matcher": "read_file", "hooks": [{"command": BLOCK}]}]}}), encoding="utf-8")
no = UI("Don't run them")
assert "Hi" in call(no, tool="read_file", path="index.html") and no.asked == ["Run this project's hooks?"]
again = UI("Trust this folder")
assert "Hi" in call(again, tool="read_file", path="index.html") and not again.asked   # declined: not asked again
hooks._session_trust.clear()
yes = UI("Trust this folder")
assert "PreToolUse hook blocked it" in call(yes, tool="read_file", path="index.html") and yes.asked
assert hooks.is_trusted(W) and hooks._norm(W) in settings.get().data["trusted_folders"]   # remembered
hooks._session_trust.clear()
assert hooks.is_trusted(W)
rows = hooks.configured(W)
assert rows == [{"scope": "project", "event": "PreToolUse", "matcher": "read_file", "if": "", "command": BLOCK,
                 "timeout": hooks.DEFAULT_TIMEOUT, "onFailure": "continue"}]
(ws / ".tandem" / "settings.json").unlink()

# ── UserPromptSubmit can refuse a goal before any model is called ────────────────────────────────────────────────
import agent_core  # noqa: E402
set_user_hooks({"UserPromptSubmit": [{"hooks": [{"command": BLOCK.replace("block.py", "block_goal.py")}]}]})
script("block_goal.py", "import sys\nprint('goals must mention tests', file=sys.stderr)\nsys.exit(2)\n")
called = []
agent_core.call_role = lambda *a, **k: called.append(1) or {"response": "{}"}
try:
    agent_core.generate_plan(UI(), "build a site", "Web Design", "")
    raise AssertionError("not refused")
except agent_core.PlannerFailed as e:
    assert "UserPromptSubmit hook refused this goal: goals must mention tests" in str(e.reason) and not called

# ── broken config never breaks a run ─────────────────────────────────────────────────────────────────────────────
set_user_hooks({"PreToolUse": "not a list", "Nope": [], "Stop": [{"hooks": [{"command": ""}]}]})
assert not hooks.fire("PreToolUse", W, {"tool": "x"}).blocked and hooks.fire("Stop", W).ran == 0

# ── the Settings bridge ──────────────────────────────────────────────────────────────────────────────────────────
import webbridge  # noqa: E402
api = webbridge.Api(workspace=W)
set_user_hooks({"StepDone": [{"hooks": [{"command": "npm run lint", "timeout": 120}]}]})
g = api.hooks_get()
assert g["hooks"][0]["event"] == "StepDone" and g["hooks"][0]["timeout"] == 120 and "StepDone" in g["events"]
assert api.hooks_file()["path"] == ".tandem/settings.json"
created = json.loads((ws / ".tandem" / "settings.json").read_text(encoding="utf-8"))
assert "_example_PreToolUse" in created["hooks"] and not [r for r in hooks.configured(W) if r["scope"] == "project"]
assert api.set_trust(False)["trusted"] is False and api.set_trust(True)["trusted"] is True
print("hooks tests passed")
