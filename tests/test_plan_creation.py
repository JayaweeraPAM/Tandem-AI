"""Planner-decided plan: JSON schema, validation, one retry, headline.
Run: python tests/test_plan_creation.py"""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_core  # noqa: E402
import settings  # noqa: E402
from plan import Plan, PlanError, extract_json  # noqa: E402

GOOD = {"complexity": "medium", "reasoning": "A small site. Three files, one check.",
        "steps": [
            {"id": "s1", "title": "Write index.html", "files": ["index.html"],
             "instruction": "Write the page markup.", "acceptance_check": "file exists",
             "depends_on": []},
            {"id": "s2", "title": "Write styles", "files": ["styles.css"],
             "instruction": "Write the CSS.", "acceptance_check": "page styled", "depends_on": ["s1"]},
            {"id": "s3", "title": "Verify in browser", "files": [],
             "instruction": "Open index.html.", "acceptance_check": "no console errors",
             "depends_on": ["s1", "s2"]}]}
replies, prompts = [], []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        prompts.append(body["messages"][0]["content"])
        text = replies.pop(0)
        d = json.dumps({"choices": [{"message": {"content": text}}],
                        "usage": {"prompt_tokens": 1, "completion_tokens": 1}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(d)))
        self.end_headers()
        self.wfile.write(d)


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
S = settings.get()
S.set_provider("openai_compat", enabled=True, base_url=f"http://127.0.0.1:{srv.server_port}/v1")
S.set_role("planner", provider="openai_compat", model="m", retries=0)


class UI:
    current_workspace_path = tmp
    _stop_requested = False
    design_system = ""
    planner_calls = 0

    def log_terminal(self, *a, **k): pass
    def log_ai_status(self, *a, **k): pass
    def _increment_tokens(self, n): pass


# 1. valid JSON in a code fence, with <think> noise -> accepted; no fixed count in prompt
replies[:] = ["<think>hmm</think>\n```json\n" + json.dumps(GOOD) + "\n```"]
S.set_ui(tier="premium")
ui = UI()
plan, brief = agent_core.generate_plan(ui, "build a site", "Web Design", "plain HTML", "m")
assert plan.live_count() == 3 and plan.complexity == "medium" and brief["analysis"]
p = prompts[-1]
assert "15-40 steps" in p and "NOT a limit" in p                    # tier hint, as a hint
assert "no fixed count" in p.lower() or "no fixed count" in p
assert "Group trivial work" in p and "Split anything risky" in p and "No padding" in p
assert "build a site" in p and "Working directory contents" in p and "QUALITY CHECKLIST" in p
assert "at most" not in p                                              # no count cap
assert ui.planner_calls == 1

# custom tier: no hint line
S.set_ui(tier="custom")
replies[:] = [json.dumps(GOOD)]
agent_core.generate_plan(UI(), "x", "Write code", "", "m")
assert "SIZE HINT" not in prompts[-1]

# 2. malformed once -> exactly one retry that quotes the error, then success
replies[:] = ["not json at all", json.dumps(GOOD)]
n = len(prompts)
ui = UI()
plan, _ = agent_core.generate_plan(ui, "x", "Write code", "", "m")
assert len(prompts) == n + 2 and ui.planner_calls == 2
assert "previous reply was rejected" in prompts[-1] and "no JSON object" in prompts[-1]

# 3. malformed twice -> PlannerFailed (no silent default plan)
replies[:] = ["nope", '{"complexity":"huge","reasoning":"r","steps":[]}']
try:
    agent_core.generate_plan(UI(), "x", "Write code", "", "m")
    raise SystemExit("expected PlannerFailed")
except agent_core.PlannerFailed as e:
    assert "not a valid plan" in e.reason, e.reason

# 4. validation rules
bad = [({"steps": []}, "non-empty"),
       ({"complexity": "low", "reasoning": "r", "steps": [{"title": "t"}]}, "instruction"),
       ({"complexity": "x", "reasoning": "r", "steps": [{"title": "t", "instruction": "i"}]}, "complexity"),
       ({"complexity": "low", "reasoning": "", "steps": [{"title": "t", "instruction": "i"}]}, "reasoning"),
       ({"complexity": "low", "reasoning": "r", "steps": [
           {"id": "a", "title": "t", "instruction": "i", "depends_on": ["zzz"]}]}, "depends_on")]
for data, frag in bad:
    try:
        Plan.from_data(data)
        raise SystemExit(f"accepted invalid plan: {data}")
    except PlanError as e:
        assert frag in str(e), (frag, str(e))
assert extract_json('{"a": 1}') == {"a": 1}
print("plan creation tests passed")

# gpt-oss-120b (Groq) replies with slightly broken JSON: the plan is repaired, not rejected
import json as _json  # noqa: E402
from plan import extract_json as _ej  # noqa: E402
_good = {"complexity": "low", "reasoning": "r", "steps": [
    {"id": "s1", "title": "t", "files": ["a.html"], "instruction": "Write a \"quoted\" word", "acceptance_check": "x",
     "depends_on": []},
    {"id": "s2", "title": "u", "files": ["b.css"], "instruction": "second", "acceptance_check": "y", "depends_on": ["s1"]}]}
_raw = _json.dumps(_good, indent=1)
for _name, _bad in {"missing comma": _raw.replace('"title": "t",', '"title": "t"'),
                    "trailing comma": _raw.replace('"depends_on": []', '"depends_on": [],'),
                    "raw newline": _raw.replace("Write a", "Write\na"),
                    "unescaped quote": _raw.replace('\\"quoted\\"', '"quoted"'),
                    "cut off": _raw[:_raw.index('"second"') + 4],
                    "fenced + prose": "Plan:\n```json\n" + _raw + "\n```\nDone."}.items():
    _d = _ej(_bad)
    assert len(_d["steps"]) == 2 and _d["steps"][0]["id"] == "s1", _name
try:
    _ej("no json here at all")
    raise AssertionError("accepted prose")
except Exception as _e:
    assert "no JSON" in str(_e)
print("json repair tests passed")
