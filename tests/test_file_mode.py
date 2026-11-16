"""Replay of the real Kiln Coffee failure: a fenced ```css reply was discarded as 'empty', the poisoned
history made the model copy degenerate replies, and a protocol failure was escalated to the Planner.
Run: python tests/test_file_mode.py"""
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
import settings  # noqa: E402
from plan import Plan, PlanError  # noqa: E402

settings.get().data["replan_every_n"] = 99

INDEX = """<!DOCTYPE html>
<html lang="en"><head><meta charset="UTF-8"><title>Kiln Coffee</title><link rel="stylesheet" href="style.css"></head>
<body><header class="site-header"><nav class="nav"><button id="hamburger">Menu</button></nav></header>
<main><section id="hero"><h1>Kiln Coffee</h1><a class="cta" href="#menu">Menu</a></section>
<section id="menu"><h2>Menu</h2><article class="card"><h3>A</h3><p>x</p></article></section></main>
<footer><p>12 Ember Lane</p></footer></body></html>
"""
CSS = """:root {
  --bg: #1c1410; --surface: #2a1d15; --text: #f3e6d8; --accent: #d98c3f; --radius: 12px; --space: 8px;
}
* { box-sizing: border-box; margin: 0; padding: 0; }
body { background: var(--bg); color: var(--text); font-family: system-ui, sans-serif; }
.site-header { background: var(--surface); padding: calc(var(--space) * 2); }
.nav { display: flex; gap: var(--space); }
.cta { background: var(--accent); color: var(--bg); padding: var(--space) 16px; border-radius: var(--radius); }
.card { background: var(--surface); border-radius: var(--radius); box-shadow: 0 4px 16px rgba(0,0,0,.3); }
@media (max-width: 640px) { .nav { flex-direction: column; } }
@media (prefers-reduced-motion: reduce) { * { transition: none !important; } }
"""
FENCED = "```css\n" + CSS + "```"
GOAL = "Build a single-page landing page for Kiln Coffee using plain HTML, CSS and JS. Warm dark palette."


class UI:
    def __init__(self):
        self.current_workspace_path = tempfile.mkdtemp()
        (Path(self.current_workspace_path) / "index.html").write_text(INDEX, encoding="utf-8")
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


def mk_plan():
    p = Plan.from_data({"complexity": "low", "reasoning": "r", "steps": [
        {"id": "s1", "title": "Create index.html", "instruction": "write index.html", "files": ["index.html"]},
        {"id": "s2", "title": "Create style.css with design tokens and layout",
         "instruction": "Write style.css: :root tokens for a warm dark palette, reset, layout for header, hero, cards, footer. "
                        "Classes are defined in style.css; no utility frameworks.",
         "files": ["style.css"], "acceptance_check": "style.css has :root tokens", "depends_on": ["s1"]}]})
    p.steps[0].status = "done"
    return p


def run(coder, planner=()):
    ui = UI()
    seen = {"coder": [], "planner": [], "temps": []}
    cq = list(coder)
    pq = list(planner) + [json.dumps({"ops": [{"op": "done", "summary": "ok"}], "note": "n"})]

    def fake(role, prompt, notify=None, stop=None, agent="", messages=None, temperature=None):
        if role == "coder":
            seen["coder"].append(messages)
            seen["temps"].append(temperature)
            return {"response": cq.pop(0), "eval_count": 1}
        seen["planner"].append(prompt)
        return {"response": pq.pop(0), "eval_count": 1}
    agent_core.call_role = fake
    agent_core.agent_loop(ui, GOAL, "Write code", "m", mk_plan(), "", "m")
    seen["ui"] = ui
    f = Path(ui.current_workspace_path) / "style.css"
    seen["css"] = f.read_text(encoding="utf-8") if f.is_file() else None
    return seen


# ── salvage: every plausible shape of a file reply ────────────────────────────────────────────────────────
for reply, how in ((FENCED, "fence"), ("```\n" + CSS + "```", "fence"), ("Here it is:\n```css\n" + CSS + "```\nDone.", "fence"),
                   ("css\n" + CSS, "raw"), (CSS, "raw"), ("write_file style.css: " + CSS.replace("\n", " "), "inline"),
                   ('<<<TOOL write_file path="style.css">>>\n' + CSS + "<<<END>>>", "block")):
    got, h = file_mode.salvage(reply, "style.css")
    assert got.strip().startswith((":root", "/*")) or got.strip().startswith(":root"), (h, got[:30])
    assert h == how, (how, h)
assert file_mode.salvage("```css\n:root { --a: #fff; }\nbody {", "style.css")[1] == "truncated"
assert file_mode.salvage("I cannot do that.", "style.css")[0] == ""
for bad in ("write_file style.css: 0 chars", "(your previous reply was not a usable tool call)", "",
            '{"tool":"write_file","path":"style.css"}', "ok"):
    assert file_mode.is_degenerate(bad), bad
assert not file_mode.is_degenerate(FENCED)

# ── the engine-built context ────────────────────────────────────────────────────────────────────────────
ctx = file_mode.build_context(Path(UI().current_workspace_path), "style.css", mk_plan().steps[1])
assert "site-header" in ctx and "cta" in ctx and "card" in ctx and "define EVERY one" in ctx and "PAGE STRUCTURE" in ctx, ctx
ws = Path(UI().current_workspace_path)
jsctx = file_mode.build_context(ws, "script.js", None)
assert "hamburger" in jsctx and "#menu" in jsctx, jsctx

# ── 1. a fenced ```css reply is salvaged and written on the FIRST attempt ────────────────────────────────────────
s = run([FENCED])
assert s["css"] == CSS and len(s["coder"]) == 1, len(s["coder"])
assert any("fence reply" in m for m in s["ui"].logs), "which path parsed it is logged"
assert len(s["planner"]) == 1 and "failed" not in s["planner"][0].lower().split("plan state")[0][-300:]

# ── 2. `write_file style.css: 0 chars` is degenerate; the next prompt carries no such text ────────────────────────────
s = run(["write_file style.css: 0 chars", FENCED])
assert s["css"] == CSS and len(s["coder"]) == 2
retry = json.dumps(s["coder"][1])
assert "0 chars" not in retry and "previous reply was not" not in retry and "Empty response" not in retry, retry[:300]
assert [m["role"] for m in s["coder"][1]] == ["system", "user"], "retries are fresh single-turn prompts"
assert abs(s["temps"][1] - 0.25) < 1e-6 and abs(s["temps"][0] - 0.15) < 1e-6, s["temps"]       # temperature +0.1 per retry
assert "PROTOCOL" not in retry and "different approach" not in retry

# ── 3. one source of truth for the reply format ─────────────────────────────────────────────────────────────────────
for kind in ("empty", "unparseable", "truncated", "refused", "check"):
    line = file_mode.correction_line("style.css", kind, "some detail")
    assert "one code block" in line and "JSON" not in line and "<<<" not in line and "tool" not in line.lower(), line
    assert file_mode.reply_line("style.css") in line, line
user = s["coder"][1][1]["content"]
assert user.count(file_mode.reply_line("style.css")) == 2 and "Your last reply was empty." in user, user[-300:]
assert "JSON" not in user and "<<<TOOL" not in user

# ── 4. plan integrity: no duplicate pending style.css step; a revised step is superseded ──────────────────────────
p = mk_plan()
log = p.apply_ops([{"op": "add_step", "step": {"title": "Create style.css with design tokens and base reset",
                                              "instruction": "write style.css tokens", "files": ["style.css"]}}])
assert log[0][0] == "rejected" and "already written by step s2" in log[0][1], log
assert [s_.id for s_ in p.steps] == ["s1", "s2"]
log = p.apply_ops([{"op": "add_step", "replaces": "s2", "step": {
    "title": "Create style.css (tokens and reset)", "instruction": "tokens + reset", "files": ["style.css"]}}])
assert log[0][0] == "add_step" and p.get("s2").status == "superseded", log
assert p.live_count() == 2 and p.next_runnable().title.startswith("Create style.css (tokens")
log = p.apply_ops([{"op": "add_step", "step": {"title": "Append responsive and hamburger styles to style.css",
                                              "instruction": "append the media queries", "files": ["style.css"]}}])
assert log[0][0] == "add_step", log                                   # an explicit append step with another scope is fine
p2 = mk_plan()
try:
    Plan.from_data({"complexity": "low", "reasoning": "r", "steps": [
        {"id": "a", "title": "Make css", "instruction": "x", "files": ["style.css"]},
        {"id": "b", "title": "Make css again", "instruction": "y", "files": ["style.css"]}]})
    raise AssertionError("a plan with two pending steps writing style.css must be rejected")
except PlanError as e:
    assert "style.css" in str(e)

# ── 5. end to end: style.css in at most 2 calls; the Planner is never called for a protocol error ──────────────────────
s = run(["write_file style.css: 0 chars", FENCED])
assert len(s["coder"]) <= 2 and s["css"] == CSS
for pr in s["planner"]:
    assert "Planner review" not in pr and "step s2 failed" not in pr, "protocol errors must not reach the Planner"
assert len(s["planner"]) == 1, "only the final completion check"

# a reply that is never usable: the ladder ends at the Brain (cloud), still no Planner review
s = run(["", "", "", "", ""], planner=[FENCED])
assert s["css"] == CSS, "the Brain fallback wrote the file"
assert any("Brain fallback" in m for m in s["ui"].logs)

# ── 6. the Kiln Coffee append-step failure: a big verified stylesheet, a reply holding only the NEW rules ────────────
NL = "\n"
BIG = CSS + "".join(f".extra-{i} {{ color: var(--text); margin: {i}px; padding: 4px 8px; border: 1px solid var(--accent); }}{NL}"
                    for i in range(100))
assert len(BIG) > 7000
ui = UI()
wsp = Path(ui.current_workspace_path)
(wsp / "style.css").write_text(BIG, encoding="utf-8")
ui.verified_files = {"style.css"}
ui.current_step_files = ["style.css"]
NEW_ONLY = (".menu-item { background: var(--surface); padding: 24px; }" + NL + ".about { max-width: 680px; margin: 0 auto; }" + NL
            + ".hero { text-align: center; padding: 64px 16px; }" + NL
            + ".site-footer { padding: 32px 16px; border-top: 1px solid var(--surface); }" + NL)
seen_prompts = []


def fake2(role, prompt, notify=None, stop=None, agent="", messages=None, temperature=None):
    seen_prompts.append(messages[1]["content"] if messages else prompt)
    return {"response": "```css" + NL + NEW_ONLY + "```", "eval_count": 1}


agent_core.call_role = fake2
st = agent_core.RunState()
append_step = mk_plan().steps[1]
append_step.title, append_step.instruction = "Append component styles to style.css", "Append header, hero, menu and footer styles."
ok, note = agent_core._produce_file(ui, GOAL, append_step, "style.css", st,
                                    correction=file_mode.correction_line("style.css", "check", "missing: .site-footer"))
after = (wsp / "style.css").read_text(encoding="utf-8")
assert ok, note
assert len(after) > len(BIG) and ".site-footer" in after and ".extra-99" in after, "existing rules kept, new rules merged"
assert ".extra-99" in seen_prompts[0], "a fix round shows the COMPLETE current file (no silent 5000-char cut-off)"
assert "complete contents" in seen_prompts[0]
# a file too big to reproduce is fixed by appending, and the prompt says so (same template for the correction)
huge = BIG + "/* pad */" + NL + "".join(f".pad-{i} {{ color: red; }}{NL}" for i in range(900))
(wsp / "style.css").write_text(huge, encoding="utf-8")
seen_prompts.clear()
ok, note = agent_core._produce_file(ui, GOAL, append_step, "style.css", st,
                                    correction=file_mode.correction_line("style.css", "check", "missing: .hero", True))
assert ok and "new code to add to the end" in seen_prompts[0] and "END OF CURRENT style.css" in seen_prompts[0]
assert (wsp / "style.css").read_text(encoding="utf-8").startswith(huge.rstrip())
assert file_mode.merge_css(BIG, CSS) == BIG, "rules already present are never duplicated"
print("file mode tests passed")
