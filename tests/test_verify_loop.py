"""Replay of the Kiln Coffee verify/fix failure: cross-file lint before any browser run, an engine verification
gate, fix routing to the owning step, the verified-file unlock exception, lenient JSON salvage, read guards.
Needs Chromium (Playwright). Run: python tests/test_verify_loop.py"""
import json
import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_core  # noqa: E402
import file_mode  # noqa: E402
import lint  # noqa: E402
import settings  # noqa: E402
import tools  # noqa: E402
from plan import Plan  # noqa: E402

settings.get().data["replan_every_n"] = 99

INDEX = """<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Kiln Coffee</title><link rel="stylesheet" href="style.css"></head>
<body><header class="site-header"><nav class="nav">
<button id="hamburger" aria-label="Toggle menu" aria-controls="nav-menu" aria-expanded="false">Menu</button>
<ul class="menu-list" id="nav-menu"><li><a href="#hero">Home</a></li><li><a href="#menu">Menu</a></li></ul></nav></header>
<main><section id="hero"><h1>Kiln Coffee</h1><p>Small-batch roasting.</p></section>
<section id="menu"><h2>Menu</h2><article class="card"><h3>Espresso</h3><p>Dark and sweet.</p></article></section></main>
<footer><p>12 Ember Lane</p></footer><script src="script.js"></script></body></html>
"""
CSS = """:root { --bg: #1c1410; --surface: #2a1d15; --text: #f3e6d8; --accent: #d98c3f; --space: 8px; }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text); font-family: system-ui, sans-serif; }
.site-header { background: var(--surface); padding: calc(var(--space) * 2); }
.nav { display: flex; justify-content: space-between; align-items: center; }
#hamburger { display: none; background: var(--accent); color: var(--bg); border: 0; padding: var(--space) 16px; min-height: 44px; }
.menu-list { display: flex; gap: var(--space); list-style: none; margin: 0; padding: 0; }
.menu-list a { color: var(--text); }
.card { background: var(--surface); padding: 16px; border-radius: 12px; }
@media (max-width: 768px) { #hamburger { display: block; } .menu-list { display: none; flex-direction: column; }
  .menu-list.open { display: flex; position: absolute; top: 64px; left: 0; right: 0; background: var(--surface); } }
@media (prefers-reduced-motion: reduce) { * { transition: none !important; animation: none !important; } }
"""
GOOD_JS = """const btn = document.getElementById('hamburger');
const menu = document.getElementById('nav-menu');
function setOpen(open) {
  menu.classList.toggle('open', open);
  btn.setAttribute('aria-expanded', String(open));
}
btn.addEventListener('click', () => setOpen(!menu.classList.contains('open')));
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') setOpen(false); });
menu.querySelectorAll('a').forEach((a) => a.addEventListener('click', () => setOpen(false)));
"""
BAD_JS = GOOD_JS + "const closeBtn = document.querySelector('.close-btn');\ncloseBtn.addEventListener('click', () => setOpen(false));\n"
GOAL = "Build a single-page landing page for Kiln Coffee using plain HTML, CSS and JS. Warm dark palette, hamburger menu."


def project(js):
    d = Path(tempfile.mkdtemp())
    (d / "index.html").write_text(INDEX, encoding="utf-8")
    (d / "style.css").write_text(CSS, encoding="utf-8")
    if js is not None:
        (d / "script.js").write_text(js, encoding="utf-8")
    return d


# ── 1. lint catches the real defects, before any browser run ─────────────────────────────────────────────────
f = lint.lint_project(project(BAD_JS), final=True)
errs = [x.text() for x in f if x.sev == "error"]
assert any("script.js:10 '.close-btn' not found in index.html" in e and "guard" in e for e in errs), errs
assert not [x for x in lint.lint_project(project(GOOD_JS), final=True) if x.sev == "error"], "the good page lints clean"

d = project("const b = document.getElementById('hamburger');\nconst m = document.getElementById('nav-menu');\n"
            "b.addEventListener('click', () => m.classList.toggle('active'));\n")
(d / "style.css").write_text(CSS.replace(".menu-list.open", ".menu-list:not(.hidden)"), encoding="utf-8")
errs = [x.text() for x in lint.lint_project(d) if x.sev == "error"]
assert any("toggles class 'active'" in e and "not(.hidden)" in e.replace(":", ":") or "toggle 'hidden'" in e for e in errs), errs

d = project(GOOD_JS)
(d / "style.css").write_text(CSS.replace("padding: calc(var(--space) * 2)", "padding: var(--space) * 2"), encoding="utf-8")
errs = [x.text() for x in lint.lint_project(d) if x.sev == "error"]
assert any("arithmetic outside calc()" in e and "style.css:4" in e and "calc(" in e for e in errs), errs

d = project(GOOD_JS)
(d / "style.css").write_text(CSS.replace("background: var(--surface); padding", "background: #ffffff; padding")
                             .replace(".nav {", "#hamburger { display: block; }\n.nav {"), encoding="utf-8")
errs = " | ".join(x.text() for x in lint.lint_project(d) if x.sev == "error")
assert "header background" in errs and "contrast" in errs, errs
assert "hamburger button is displayed at desktop widths" in errs or "hamburger" in errs

# ── 2. the repeated read is refused; reads are capped per step ───────────────────────────────────────────────────────
class UI:
    def __init__(self, files=None):
        self.current_workspace_path = str(project(None))
        for k, v in (files or {}).items():
            (Path(self.current_workspace_path) / k).write_text(v, encoding="utf-8")
        self.session_history, self.current_turns = [], []
        self._stop_requested = False
        self.planner_calls = 0
        self.verify_state, self.plan_brief, self.design_system, self.design_ctx = {}, {}, "", {}
        self.logs = []

    def log_terminal(self, m, tag="info"): self.logs.append(m)
    def log_ai_status(self, *a): pass
    def log_ai_step(self, *a): pass
    def log_ai_result(self, *a): pass
    def log_tool_call(self, *a): pass
    def _show_diff(self, *a): pass
    def refresh_file_tree(self, *a): pass
    def _increment_tokens(self, n): pass
    def show_llm_error(self, d): self.logs.append("LLM ERROR")
    def set_running(self, r): pass
    def log_plan_change(self, k, t): pass
    def update_checklist(self, p): pass
    def ask_user(self, t, m, b): return b[-1]


class Step:
    id, files = "s4", ["script.js"]


u = UI({"a.txt": "alpha alpha alpha alpha", "b.txt": "beta beta beta beta beta", "c.txt": "gamma gamma gamma gamma"})
rd = lambda name: agent_core._guarded_execute(u, Step, "read_file", {"tool": "read_file", "path": name},   # noqa: E731
                                              json.dumps({"tool": "read_file", "path": name}))
assert rd("index.html").startswith(os.path.join(u.current_workspace_path, "index.html")), "first read works"
r = rd("index.html")
assert r.startswith("Refused to run read_file") and "already in your context" in r, r
assert rd("a.txt").startswith(os.path.join(u.current_workspace_path, "a.txt"))
assert "at most 2 reads per step" in rd("b.txt")
(Path(u.current_workspace_path) / "index.html").write_text(INDEX + "<!-- changed -->", encoding="utf-8")

# ── 3. lenient salvage of a JSON write_file with unescaped inner quotes ───────────────────────────────────────────────
bad_json = ('{"tool":"write_file","path":"script.js","content":"const a = document.querySelector("#nav-menu");\\n'
            'function f() { return \'y\'; }\\nf();\\n"}')
body, how = file_mode.salvage(bad_json, "script.js")
assert how == "json-lenient" and 'querySelector("#nav-menu")' in body and body.count("\n") == 3, (how, body)
assert file_mode.salvage('{"tool":"write_file","path":"script.js","content":"function f() {\\n', "script.js")[0] == "", \
    "a genuinely truncated JSON reply is still not accepted"

# ── 4. the verified-file lock has an exception when a later check fails ─────────────────────────────────────────────────
u = UI()
u.verified_files = {"script.js"}
u.current_step_files = ["style.css"]
w = lambda: tools.execute_tool(json.dumps({"tool": "write_file", "path": "script.js", "content": GOOD_JS}), u)   # noqa: E731
(Path(u.current_workspace_path) / "script.js").write_text(GOOD_JS + "// v0\n", encoding="utf-8")
assert "already verified" in w()
u.unlocked_files = {"script.js"}
assert w().startswith("Written ->")

# ── 5. script.js with .close-btn: flagged at the write, fixed in <= 3 coder calls, Planner only confirms ──────────────────────
def mk_plan(done_js):
    p = Plan.from_data({"complexity": "low", "reasoning": "r", "steps": [
        {"id": "s3", "title": "Create index.html", "instruction": "write index.html", "files": ["index.html"]},
        {"id": "s4", "title": "Create script.js with the hamburger toggle",
         "instruction": "Toggle the menu: click the hamburger, Escape and link clicks close it, keep aria-expanded in sync.",
         "files": ["script.js"], "depends_on": ["s3"]},
        {"id": "s5", "title": "Verify in the browser", "instruction": "engine gate", "depends_on": ["s4"]}]})
    p.steps[0].status = "done"
    if done_js:
        p.steps[1].status = "done"
    return p


def run(ui, coder, plan, goal_type="Write code"):
    seen = {"coder": [], "planner": []}
    cq = list(coder)

    def fake(role, prompt, notify=None, stop=None, agent="", messages=None, temperature=None):
        if role == "coder":
            seen["coder"].append(messages)
            return {"response": cq.pop(0), "eval_count": 1}
        seen["planner"].append(prompt)
        return {"response": json.dumps({"ops": [{"op": "done", "summary": "ok"}], "note": "n"}), "eval_count": 1}
    agent_core.call_role = fake
    agent_core.agent_loop(ui, GOAL, goal_type, "m", plan, "", "m")
    return seen


ui = UI()
ws = Path(ui.current_workspace_path)
(ws / "style.css").write_text(CSS, encoding="utf-8")
plan = mk_plan(False)
plan.steps.pop()                                            # no verify step for this scenario
seen = run(ui, ["```js\n" + BAD_JS + "```", "```js\n" + GOOD_JS + "```"], plan)
assert (ws / "script.js").read_text(encoding="utf-8") == GOOD_JS, "the fix replaced the failing script"
assert len(seen["coder"]) <= 3, len(seen["coder"])
assert any("script.js:10 '.close-btn' not found in index.html" in m for m in ui.logs), "lint flagged it before any browser run"
fix_prompt = json.dumps(seen["coder"][1])
assert ".close-btn" in fix_prompt and "FILE script.js" in fix_prompt and "const btn" in fix_prompt, \
    "the fix prompt holds the relevant lines and the exact diagnosis (no read_file needed)"
assert "<<<SEARCH" in fix_prompt, "fix rounds ask for edits, not a regenerated file"
assert "read_file" not in fix_prompt

# ── 6. engine verification gate: lint -> route to the owner of script.js -> real 4-viewport table ──────────────────────
# (this section tests the FUNCTIONAL gate; the design lint is advisory in Simple and is covered by test_design_lint.py)
settings.get().data["ui"]["tier"] = "simple"
ui = UI({"script.js": BAD_JS})
ws = Path(ui.current_workspace_path)
(ws / "style.css").write_text(CSS, encoding="utf-8")
plan = mk_plan(True)                                        # s4 already done (and "verified") with the bug in it
ui.verified_files = {"index.html", "style.css", "script.js"}
seen = run(ui, ["```js\n" + GOOD_JS + "```"], plan, goal_type="Web Design")
assert len(seen["coder"]) == 1, "one routed fix, no coder involvement in the verification itself"
assert (ws / "script.js").read_text(encoding="utf-8") == GOOD_JS
joined = "\n".join(ui.logs)
assert "fixing script.js (owned by step s4)" in joined, joined[-800:]
assert "VERIFIED: all" in joined and "FAIL" not in joined.split("VERIFIED: all")[0].split("Engine verification")[-1], joined[-1500:]
assert ui.verify_state.get("ok") is True
assert plan.get("s5").status == "done"
assert "script.js" not in getattr(ui, "unlocked_files", set()), "the file is locked again after the fix"
print("verify loop tests passed")
