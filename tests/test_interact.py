"""Browser interaction probe + Reviewer-led fixing.
- the real Northwind build: the probe catches the overlay covering the page, the one-column grid, the never-rendered
  filter tabs, the modal that never shows, the empty theme button and the 404;
- a correctly built page passes every check (no false alarms);
- the Reviewer turns failures into exact per-file fixes for the Coder, with a fallback when it fails;
- the verify step: layout passes -> probe fails -> Reviewer -> Coder -> re-verify -> VERIFIED.
Run: python tests/test_interact.py"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["APPDATA"] = tempfile.mkdtemp()
import agent_core  # noqa: E402
import interact  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures"
GOAL = ("Projects: a responsive grid of project cards in a JavaScript array. Filter tabs: All, Residential, "
        "Commercial. A live search box filters by title. Clicking a project card opens an animated modal with the "
        "full write-up; Escape closes it. A light/dark mode toggle that remembers the choice.")

broken = interact.run(FIX / "northwind_broken", GOAL)
assert not broken.error, broken.error
fails = {r.check: r for r in broken.failures}
assert "page is not covered on load" in fails and "div.modal" in fails["page is not covered on load"].detail
assert "1 column" in fails["item grid has columns"].detail
assert "filter tabs are rendered" in fails and "filter-tabs" in fails["filter tabs are rendered"].detail
assert "clicking an item opens it" in fails
assert "theme toggle is labelled" in fails
assert "every referenced file exists" in fails and "hero.jpg" in fails["every referenced file exists"].detail
passed = {r.check for r in broken.results if r.ok}
assert {"search filters as you type", "theme toggle changes the colours"} <= passed, passed

ok = interact.run(FIX / "gallery_ok", "a gallery grid with filter tabs, a live search box, clicking a card opens a "
                                      "modal, and a dark/light mode toggle")
assert ok.passed and len(ok.results) >= 10, ok.table()

assert interact.wants("a plain landing page for a bakery") == {"search": False, "tabs": False, "modal": False,
                                                              "theme": False}


# ── the Reviewer turns measured failures into exact fixes ────────────────────────────────────────────────────
class UI:
    _stop_requested = False

    def __init__(self, ws):
        self.current_workspace_path, self.logs = str(ws), []

    def log_terminal(self, m, tag="info"):
        self.logs.append(m)


ws = Path(tempfile.mkdtemp())
for f in ("index.html", "style.css", "script.js"):
    (ws / f).write_text((FIX / "northwind_broken" / f).read_text(encoding="utf-8"), encoding="utf-8")
seen = {}


def reviewer(role, prompt, **kw):
    seen["prompt"] = prompt
    return {"response": json.dumps({"fixes": [
        {"file": "script.js", "check": "filter tabs are rendered", "cause": "initFilters queries .filter-tabs button "
         "but nothing creates the buttons", "change": "create one <button data-category> per category in .filter-tabs "
         "before initFilters()"},
        {"file": "./style.css", "check": "item grid has columns", "cause": ".projects-grid is a class but the HTML "
         "uses id projects-grid", "change": "rename the selector to #projects-grid"}]}), "eval_count": 10}


agent_core.call_role = reviewer
out = agent_core._reviewer_diagnose(UI(ws), GOAL, str(ws), broken)
assert [f.file for f in out] == ["script.js", "style.css"] and all(f.code == "review-fix" for f in out)
assert "FIX: rename the selector to #projects-grid" in out[1].msg
assert "MEASURED" in seen["prompt"].upper() and "=== script.js" in seen["prompt"] and "div.modal" in seen["prompt"]

agent_core.call_role = lambda role, prompt, **kw: {"error": "503 overloaded"}
fb = agent_core._reviewer_diagnose(UI(ws), GOAL, str(ws), broken)
assert fb and all(f.code == "interact" for f in fb) and {f.file for f in fb} <= {"script.js", "style.css", "index.html"}

# ── the verify step: layout ok -> probe fails -> Reviewer -> Coder -> re-verify passes ───────────────────────
import verifier  # noqa: E402


class Rep:
    passed, error, findings = True, "", []

    def table(self):
        return "layout ok"

    def warnings(self):
        return []

    def failures(self):
        return []


verifier.verify = lambda *a, **k: Rep()
probes = [broken, ok]
interact.run = lambda *a, **k: probes.pop(0)
routed = []
agent_core._route_fixes = lambda ui, goal, plan, step, findings, st: routed.append(findings) or True
agent_core.call_role = reviewer
agent_core._critique = lambda ui, ws: []


class VUI(UI):
    def __init__(self, ws):
        super().__init__(ws)
        self.design_ctx, self.verify_state = {"visual": True}, {}


step = type("S", (), {"id": "s7", "title": "Verify in the browser"})()
res = agent_core._run_verify_step_inner(VUI(ws), GOAL, "Web Design", None, step, None)
assert res["ok"] and len(routed) == 1 and routed[0][0].code == "review-fix", (res, routed)
print("interaction probe tests passed")
