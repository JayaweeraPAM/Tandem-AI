"""Coder tool loop hardening: bad writes are refused, history is compact chat turns, the engine verifies the
step in code, loops escalate. Mock coder, real tools / guards / checks. Run: python tests/test_write_guard.py"""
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
import reply_parse  # noqa: E402
import settings  # noqa: E402
import step_check  # noqa: E402
import tools  # noqa: E402
import write_guard  # noqa: E402
from monitor import bus  # noqa: E402
from plan import Plan  # noqa: E402

settings.get().data["replan_every_n"] = 99

GOOD = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Kiln Coffee</title></head>
<body>
<header class="site-header"><nav class="nav"><a href="#hero">Home</a><a href="#menu">Menu</a>
<button id="hamburger" aria-label="Toggle menu">Menu</button></nav></header>
<main>
<section id="hero"><h1>Kiln Coffee</h1><p>Small-batch roasting in the heart of the city.</p><a class="cta" href="#menu">See the menu</a></section>
<section id="menu"><h2>Menu</h2>
<article class="card"><h3>Espresso</h3><p>Dark, sweet, short.</p><span>$3</span></article>
<article class="card"><h3>Flat white</h3><p>Silky microfoam.</p><span>$4</span></article>
<article class="card"><h3>Cold brew</h3><p>Steeped for 18 hours.</p><span>$5</span></article></section>
<section id="about"><h2>About</h2><p>We roast on Tuesdays and Fridays.</p></section>
</main>
<footer><address>12 Ember Lane</address></footer>
</body>
</html>
"""
ONE_CARD = GOOD.replace('<article class="card"><h3>Flat white</h3><p>Silky microfoam.</p><span>$4</span></article>\n', "") \
    .replace('<article class="card"><h3>Cold brew</h3><p>Steeped for 18 hours.</p><span>$5</span></article>', "")
BLOCK = lambda body, path="index.html": f'<<<TOOL write_file path="{path}">>>\n{body}<<<END>>>'   # noqa: E731


class UI:
    def __init__(self):
        self.current_workspace_path = tempfile.mkdtemp()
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
    return Plan.from_data({"complexity": "low", "reasoning": "r", "steps": [{
        "id": "s1", "title": "Create index.html",
        "instruction": "Write index.html: header with nav and a hamburger button, main with hero (one h1), "
                       "menu section with 3 article cards, about section, footer.",
        "files": ["index.html"], "acceptance_check": "one h1, nav button, 3 article cards"}]})


def run(coder_replies, planner_replies=(), done_reasons=None, pre=None):
    ui = UI()
    ws = Path(ui.current_workspace_path)
    if pre:
        (ws / "index.html").write_text(pre, encoding="utf-8")
    coder, planner = list(coder_replies), list(planner_replies) + [json.dumps({"ops": [{"op": "done", "summary": "ok"}], "note": "n"})]
    seen = {"messages": [], "coder_calls": 0, "disk": [], "planner": []}
    reasons = list(done_reasons or [])

    def fake(role, prompt, notify=None, stop=None, agent="", messages=None):
        if role == "coder":
            seen["coder_calls"] += 1
            seen["messages"].append(messages)
            f = ws / "index.html"
            seen["disk"].append(f.read_text(encoding="utf-8") if f.is_file() else None)
            out = {"response": coder.pop(0), "eval_count": 1}
            if reasons:
                out["done_reason"] = reasons.pop(0)
            return out
        if role == "reviewer":
            seen.setdefault("reviewer", []).append(prompt)
            cur = (ws / "index.html").read_text(encoding="utf-8")
            return {"response": json.dumps({"edits": [
                {"search": "x", "replace": "y"},                                     # no `file`: must be rejected
                {"file": "index.html", "search": cur, "replace": GOOD}]}), "eval_count": 1}
        seen["planner"].append(prompt)
        return {"response": planner.pop(0), "eval_count": 1}
    agent_core.call_role = fake
    agent_core.agent_loop(ui, "Build a landing page with plain HTML, CSS and JS", "Write code", "m", mk_plan(), "", "m")
    seen["ui"], seen["ws"] = ui, ws
    seen["final"] = (ws / "index.html").read_text(encoding="utf-8") if (ws / "index.html").is_file() else None
    seen["logs"] = list(getattr(ui, "logs", []))
    return seen


def never_worse(seen, good=GOOD):
    """Once a good version is on disk it is never replaced by a worse one."""
    started = False
    for snap in seen["disk"] + [seen["final"]]:
        if snap == good:
            started = True
        elif started:
            raise AssertionError("a good file was overwritten by a worse version")


def history_clean(seen):
    for msgs in seen["messages"]:
        for m in msgs or []:
            if m["role"] == "assistant":
                assert "<<<TOOL" not in m["content"] and '"content"' not in m["content"] and len(m["content"]) < 220, m["content"][:120]


# ── parser ────────────────────────────────────────────────────────────────────────────────────
p = reply_parse.parse_reply(BLOCK("<html>x</html>\n"))
assert p.kind == "delimited" and p.tool == "write_file" and json.loads(p.tool_json)["path"] == "index.html"
p = reply_parse.parse_reply('<<<TOOL write_file path="a.css">>>\n```css\nbody{color:red}\n```\n<<<END>>>')
assert json.loads(p.tool_json)["content"] == "body{color:red}\n"              # fences stripped defensively
assert reply_parse.parse_reply('<<<TOOL write_file path="a.css">>>\nbody{').truncated
assert reply_parse.parse_reply('{"tool":"write_file","path":"a","content":"<html').truncated
p = reply_parse.parse_reply(BLOCK("<html>x</html>\n") + '\n{"tool":"read_file","path":"a"}')
assert p.multi and p.tool == "write_file"
p = reply_parse.parse_reply('{"tool":"read_file","path":"a"} {"tool":"step_done","message":"x"}')
assert p.multi and p.tool == "read_file"

# ── 1. empty reply, then a complete file: engine verifies and finishes ────────────────────────────────────
s = run(["", BLOCK(GOOD)])
assert s["final"] == GOOD and s["coder_calls"] <= 3, s["coder_calls"]
never_worse(s)
history_clean(s)

# ── 2. truncated JSON reply: refused, file never written, then a good write ─────────────────────────────────
s = run(['{"tool":"write_file","path":"index.html","content":"<!DOCTYPE html>\\n<html><head><title>x</title></head>\\n<body class=\\"bg-[var(--prima\\n', BLOCK(GOOD)])
assert s["final"] == GOOD and s["coder_calls"] <= 3
assert s["disk"][1] is None, "the truncated reply must not create a file"
history_clean(s)

# ── 3. two tools in one reply: only the first executes ───────────────────────────────────────────────────
s = run([BLOCK(GOOD) + '\n{"tool":"write_file","path":"index.html","content":"EMPTY"}'])
assert s["final"] == GOOD and s["coder_calls"] == 1

# ── 4. a rewrite that shrinks a verified file by >30% (or is a placeholder stub) is refused ───────────────────────────
ui = UI()
ws = Path(ui.current_workspace_path)
(ws / "index.html").write_text(GOOD, encoding="utf-8")
ui.verified_files = {"index.html"}
ui.current_step_files = ["index.html"]
short = "<!DOCTYPE html><html><head><title>x</title></head><body><h1>Hi there</h1></body></html>"
r = tools.execute_tool(json.dumps({"tool": "write_file", "path": "index.html", "content": short}), ui)
assert r.startswith("Refused to run write_file") and "shorter than the verified version" in r, r
assert (ws / "index.html").read_text(encoding="utf-8") == GOOD
r = tools.execute_tool(json.dumps({"tool": "write_file", "path": "index.html",
                                   "content": GOOD.replace("<h1>", "<!-- Add two more cards here --><h1>")}), ui)
assert "placeholder" in r and (ws / "index.html").read_text(encoding="utf-8") == GOOD, r
r = tools.execute_tool(json.dumps({"tool": "write_file", "path": "index.html", "content": ""}), ui)
assert "cut off or empty" in r and (ws / "index.html").read_text(encoding="utf-8") == GOOD
ui.current_step_files = ["style.css"]                                  # a verified file the step does not own
r = tools.execute_tool(json.dumps({"tool": "write_file", "path": "index.html", "content": GOOD + " "}), ui)
assert "already verified" in r
# damaged on disk (an external 0-byte write): restored from the last-good backup
ui.current_step_files = ["index.html"]
tools.execute_tool(json.dumps({"tool": "write_file", "path": "index.html", "content": GOOD.replace("Menu", "Our menu")}), ui)
(ws / "index.html").write_text("", encoding="utf-8")
tools.execute_tool(json.dumps({"tool": "write_file", "path": "index.html", "content": "x"}), ui)
assert len((ws / "index.html").read_text(encoding="utf-8")) > 500, "restored from backup"
assert (ws / ".tandem" / "backups").is_dir() and list((ws / ".tandem" / "backups").glob("*.good"))
assert not list(ws.glob("*.tandem-tmp")), "atomic write leaves no temp file"

# the same through the loop: a good verified file, then the coder tries a shrinking rewrite
s = run([BLOCK(GOOD), BLOCK(short)])
assert s["final"] == GOOD and s["coder_calls"] == 1, "the step is complete after the first good write"

# ── 5. a valid write that fails its acceptance check: the exact failed check goes back, then a good write ──────────────────
s = run([BLOCK(ONE_CARD), BLOCK(ONE_CARD)])
assert s["final"] == GOOD and s["coder_calls"] == 2, s["coder_calls"]
assert len(s.get("reviewer", [])) == 1, "an identical regeneration is rejected and the strategy switches to the Reviewer"
assert any("identical" in m or "<2% change" in m for m in s["logs"]), "the identical regeneration is rejected, not saved"
assert any("without a matching `file` were rejected" in m for m in s["logs"])
assert "measured facts" in s["reviewer"][0] and "index.html" in s["reviewer"][0]
assert any("missing: 3 article cards, found 1" in m["content"] for msgs in s["messages"] for m in (msgs or []) if m["role"] == "user"),     "the exact failed check goes back to the model"
history_clean(s)

# ── 6. done_reason=length is treated as truncation ─────────────────────────────────────────────────────────────────────
cut_at = GOOD.index("\n", 300) + 1
s = run([BLOCK(GOOD[:cut_at]), "```html\n" + GOOD[cut_at:] + "```"], done_reasons=["length", "stop"])
assert s["final"] == GOOD and s["coder_calls"] == 2, "an output-limit cut is continued and finished"
events = []
# ── 7. engine checks give exact messages ──────────────────────────────────────────────────────────────────────────────
ws2 = Path(tempfile.mkdtemp())
(ws2 / "index.html").write_text(GOOD.replace("<h1>Kiln Coffee</h1>", "<h1>A</h1><h1>B</h1>").replace(
    "</footer>", '<img src="placeholder.jpg"></footer>'), encoding="utf-8")
okc, fails, files = step_check.check_step(ws2, mk_plan().steps[0], "")
assert not okc and any("exactly one <h1>, found 2" in f for f in fails) and any("placeholder.jpg does not exist" in f for f in fails), fails
(ws2 / "index.html").write_text(GOOD, encoding="utf-8")
assert step_check.check_step(ws2, mk_plan().steps[0], "")[0]

# ── 8. the Model Monitor sees guard events and done_reason ──────────────────────────────────────────────────────────────
import queue  # noqa: E402
bus.guard("coder", "rejected", "index.html", "test reason")
bus.end_call(1, "coder", True, "x", "", 1, 1, 1, 1, done_reason="length")
types = []
while True:
    try:
        types.append(bus.q.get_nowait())
    except queue.Empty:
        break
assert any(e["type"] == "guard" and e["kind"] == "rejected" for e in types)
assert any(e["type"] == "call_end" and e.get("done_reason") == "length" for e in types)
print("write guard tests passed")
