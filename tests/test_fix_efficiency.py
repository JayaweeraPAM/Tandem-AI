"""Replays the Kiln Coffee fix-loop run: every waste it showed is now prevented or diagnosed.
Run: python tests/test_fix_efficiency.py (browser parts need Playwright)."""
import json
import os
import sys
import tempfile
import time
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import autofix  # noqa: E402
import fixer  # noqa: E402
import lint  # noqa: E402
import llm  # noqa: E402
import step_check  # noqa: E402
import verifier  # noqa: E402
from providers import ProviderError  # noqa: E402

HTML = """<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Kiln</title><link rel="stylesheet" href="style.css"></head><body>
<header class="site-header"><button class="menu-toggle" aria-controls="nav-menu" aria-expanded="false" aria-label="Menu">=</button>
<nav id="nav-menu" class="nav-links"><a href="#about">About</a></nav></header>
<main><section id="hero" class="hero"><div class="hero-content"><h1 class="hero-title">Kiln Coffee</h1></div></section>
<section id="about"><h2>About</h2><p>We roast on Tuesdays.</p></section></main><footer>f</footer>
<script src="script.js"></script></body></html>"""


def ws_with(css, js="", html=HTML):
    ws = Path(tempfile.mkdtemp())
    (ws / "index.html").write_text(html, encoding="utf-8")
    (ws / "style.css").write_text(css, encoding="utf-8")
    (ws / "script.js").write_text(js, encoding="utf-8")
    return ws


# 1. nested querySelector that is always null (#nav-menu IS .nav-links)
ws = ws_with(":root{--a:#fff}", "const navMenu = document.getElementById('nav-menu');\n"
                                "const navLinks = navMenu?.querySelector('.nav-links');\n")
f = [x for x in lint.lint_project(ws) if x.code == "js-nested-self"]
assert f and "always null" in f[0].msg and f[0].line == 2, f

# 3 + 4. @import moved to the top; soft / non-breaking hyphens stripped; invalid values flagged and dropped
css = (":root{--accent:#d98c3f}\n.logo{white-space:nor­w‑space;font-weight:700}\n"
       ".btn:hover{background:darken(var(--accent),10%)}\n@import url('https://fonts.googleapis.com/css2?family=Inter');\n")
ws = ws_with(css)
codes = {x.code for x in lint.lint_project(ws)}
assert {"css-invalid", "css-import"} <= codes, codes
new, notes = autofix.fix_css(css, supports=lambda pairs: [not v.startswith("norw") for p, v in pairs])
assert new.startswith("@import url("), new[:60]
assert "­" not in new and "‑" not in new and "white-space" not in new and "darken" not in new
assert any("invisible" in n for n in notes) and any("Sass" in n for n in notes) and any("@import" in n for n in notes)
assert autofix.sanitize_file_body("a.css", "x­y") == "xy" and autofix.sanitize_file_body("a.md", "x­y") == "x­y"

# 7. a three-file fix list is split per file (never sent to one call)
fails = ["index.html: missing a <button> for the mobile nav (hamburger)", "style.css:12 class 'menu-grid' has no rule",
         "script.js:4 '#nav' not found in index.html", "style.css: needs :root tokens"]
g = fixer.group_by_file(fails, ["index.html", "style.css", "script.js"])
assert set(g) == {"index.html", "style.css", "script.js"} and len(g["style.css"]) == 2


# 6 + 9. identical regeneration rejected; same file twice -> strategy switch to the Reviewer; Reviewer 503 never blocks
class Rig:
    def __init__(self, coder_replies, reviewer_reply):
        self.ws = ws_with(".a{color:red}\n")
        self.cq, self.rv, self.logs, self.eff, self.prompts = list(coder_replies), reviewer_reply, [], {}, []
        self.fx = fixer.Fixer(self.ws, ["style.css", "index.html", "script.js"], self.check, self.write, self.coder,
                              self.reviewer, self.logs.append, self.eff)

    def check(self):
        css = (self.ws / "style.css").read_text(encoding="utf-8")
        return [] if ".menu-grid" in css else ["style.css: classes used in index.html but not defined: menu-grid"]

    def write(self, rel, text, engine_edit=False):
        (self.ws / rel).write_text(text, encoding="utf-8")
        return True

    def coder(self, msgs, mt):
        self.prompts.append(msgs)
        return {"response": self.cq.pop(0), "eval_count": 5}

    def reviewer(self, prompt):
        self.prompts.append(prompt)
        return self.rv


same = "```css\n.a{color:red}\n```"
r = Rig([same, same], {"response": json.dumps({"edits": [{"file": "style.css", "search": "",
                                                           "replace": ".menu-grid{display:grid}"}]})})
ok, left = r.fx.run(r.check())
assert ok and not left, (left, r.logs)
assert r.eff.get("identical_regenerations_rejected") == 1, r.eff
assert r.eff.get("strategy_switches", 0) >= 1 and r.eff.get("reviewer_calls") == 1, r.eff
assert len([p for p in r.prompts if isinstance(p, list)]) == 1, "no second identical Coder call: the strategy switched"
assert (r.ws / "style.css").read_text(encoding="utf-8").count(".a{color:red}") == 1, "the identical reply was not saved"
coder_prompt = r.prompts[0][0]["content"] + r.prompts[0][1]["content"]
assert "<<<SEARCH" in coder_prompt and len(coder_prompt) < 2500, len(coder_prompt)

r = Rig([same, same], {"error": "[NVIDIA NIM] server (HTTP 503): content safety screening is temporarily unavailable"})
t0 = time.time()
ok, left = r.fx.run(r.check())
assert not ok and left and time.time() - t0 < 5, "a Reviewer outage ends this file's attempts quickly, never hangs"
assert any("Reviewer unavailable" in m for m in r.logs)

# edits apply; an edit that adds lint errors is reverted
r = Rig(["<<<EDIT style.css>>>\n<<<SEARCH\n\n===\n.menu-grid{display:grid}\n>>>"], {"error": "x"})
ok, _ = r.fx.run(r.check())
assert ok and ".menu-grid{display:grid}" in (r.ws / "style.css").read_text(encoding="utf-8")
assert fixer.parse_edits("<<<<<<< SEARCH\n  12| .a{}\n=======\n.b{}\n>>>>>>> REPLACE", "x.css") == [(".a{}", ".b{}")]

# 10. Reviewer 503 on the primary provider: the fallback answers, and the provider cools down (no retry storm)
calls = []


def fake_chat(pid, model, prompt, r, notify, stop, label, **kw):
    calls.append(pid)
    if pid == "nvidia":
        raise ProviderError("server", "HTTP 503 content safety screening is temporarily unavailable", 503)
    from providers import ChatResult, Usage
    return ChatResult(text='{"edits": []}', usage=Usage(10, 5)), 1


llm._chat_with_retry = fake_chat
llm.resolve_role = lambda role: {"provider": "nvidia", "model": "m", "fallback_provider": "openrouter",
                                 "fallback_model": "f"}
out = llm.call_role("reviewer", "p")
assert out.get("used_fallback") and calls == ["nvidia", "openrouter"], (out, calls)
out = llm.call_role("reviewer", "p")
assert calls[-1] == "openrouter" and calls.count("nvidia") == 1, "the cooling provider is skipped, not retried"
assert llm.role_options({"model": "m"}, "openai", "reviewer").json_mode and \
    llm.role_options({"model": "m"}, "openai", "reviewer").max_tokens == 800

# 2 + 5 + 8 need a real browser
if verifier.dom_eval(ws, "index.html", "() => 1") == 1:
    # 2. the specificity conflict from the run: nav#nav-menu (1,0,1) beats .nav-links.is-open (0,2,0)
    css = (".menu-toggle{display:none;min-width:44px;min-height:44px}\n@media (max-width:768px){.menu-toggle{display:"
           "inline-flex}nav#nav-menu{display:none}}\n.nav-links.is-open{display:block}\n")
    js = ("const b=document.querySelector('.menu-toggle'),n=document.getElementById('nav-menu');"
          "b.addEventListener('click',()=>{const o=n.classList.toggle('is-open');b.setAttribute('aria-expanded',String(o));});")
    rep = verifier.verify(ws_with(css, js), "landing page with hamburger", viewports=(375,))
    row = next(x for x in rep.rows if x.check.startswith("menu visible"))
    assert not row.ok and row.file == "style.css", row
    assert "`nav#nav-menu` (1,0,1)" in row.detail and "`.nav-links.is-open` (0,2,0)" in row.detail, row.detail
    link = next(x for x in rep.rows if x.check.startswith("clicking a menu link"))
    assert link.advisory, "a menu that never opened is not blamed twice on script.js"

    # 5. dark text on a dark overlay -> hint to use the LIGHT text token (never on-accent)
    css = (":root{--text:#f3e6d8;--on-accent:#1a1210}\nbody{margin:0;background:#120c0a}\n"
           ".hero{background:#100b09;padding:40px}\n.hero-content{color:var(--on-accent)}\n")
    rep = verifier.verify(ws_with(css), "landing page", viewports=(1440,), design=True, tier="normal")
    row = next(x for x in rep.rows if x.check.startswith("design: text contrast"))
    assert not row.ok and "color: var(--text)" in row.detail and "on-accent" not in row.detail.split("->")[-1], row.detail

    # 8. a static "missing hamburger button" guess cannot fail while the real DOM has a <button>
    page = HTML.replace('aria-label="Menu"', "")
    w8 = ws_with("", "", page)
    assert not any("missing a <button>" in x for x in step_check.check_html(w8, "index.html", "hamburger menu button")), \
        "the DOM answered: the toggle is a <button>"
    print("browser replay checks passed")
else:
    print("browser replay checks SKIPPED: Playwright is not available")
print("fix efficiency tests passed")

# the real run: gpt-oss answered a file step with edit blocks; that text must never become the file
import write_guard  # noqa: E402
assert "edit markers" in write_guard.check_write(
    "script.js", "<<<EDIT script.js>>>\n<<<SEARCH\nx\n===\ny\n>>>\nconst a = 1; const b = 2; console.log(a + b);\n", None, False)
assert write_guard.check_write("script.js", "const a = '<<<';\nconst b = 2;\nconsole.log(a, b, a + b);\n", None, False) == ""
print("edit-marker guard passed")

# the second real run: Ollama cut the stream mid-reply (ChunkedEncodingError) and the whole run crashed
import requests  # noqa: E402
import providers  # noqa: E402


class CutStream:
    def iter_content(self, chunk_size=1):
        yield b"a"
        raise requests.exceptions.ChunkedEncodingError("Response ended prematurely")


try:
    list(providers.LLMProvider._lines(CutStream()))
    raise AssertionError("no error raised")
except ProviderError as e:
    assert e.kind == "connection" and e.retryable, e
print("cut stream becomes a retryable provider error")

# third real run: script.js toggles '.visible', style.css has no rule. The fix belongs in style.css.
from plan import Plan as _Plan  # noqa: E402
w = ws_with(".primary-nav{display:flex}\n.hamburger{display:none}\n",
            "const b = document.querySelector('.menu-toggle');\nconst nav = document.getElementById('nav-menu');\n"
            "b.addEventListener('click', () => {\n  nav.classList.toggle('visible');\n});\n")
pl = _Plan.from_data({"complexity": "low", "reasoning": "r", "steps": [
    {"id": "s6", "title": "style", "instruction": "styles", "files": ["style.css"]},
    {"id": "s7", "title": "Write script.js", "instruction": "menu toggle", "files": ["script.js"]}]})
pl.steps[0].status = "done"
ok7, f7, _ = step_check.check_step(w, pl.steps[1], "landing", plan=pl)
assert not ok7 and any(x.startswith("style.css:") and "script.js:4 toggles class 'visible'" in x for x in f7), f7
assert fixer.group_by_file(f7, ["script.js", "style.css", "index.html"]).keys() == {"style.css"}, "routed to the stylesheet"
reply = ("<<<EDIT style.css>>>\n<<<SEARCH\n\n===\n#nav-menu.visible { display: block; }\n>>>")
logs, eff = [], {}
fx = fixer.Fixer(w, ["script.js", "style.css", "index.html"],
                 lambda: step_check.check_step(w, pl.steps[1], "landing", plan=pl)[1],
                 lambda rel, text, e=False: (w / rel).write_text(text, encoding="utf-8") or True,
                 lambda msgs, mt: {"response": reply}, None, logs.append, eff)
ok, left = fx.run(f7)
assert ok and "#nav-menu.visible" in (w / "style.css").read_text(encoding="utf-8"), (left, logs)
print("cross-file fix routed to style.css")

# ── the browser fix ladder across rounds (build-20261119-211353: three identical verify attempts) ──────────────
# fix_once must not stay exhausted for the rest of the step once the failing checks CHANGE, and must stop
# calling models when they do not.
calls = []
fw = ws_with(".a{color:red}\n")
fx2 = fixer.Fixer(fw, ["style.css"], lambda: [], lambda rel, text, e=False: True,
                  lambda msgs, mt: (calls.append("coder"), {"response": "```css\n.a{color:blue}\n```"})[1],
                  lambda prompt: (calls.append("reviewer"), {"response": "{}"})[1], lambda m: None, {})
A = ["style.css: contrast 1.9:1"]
B = ["style.css: tap target 42px"]
assert fx2.fix_once("style.css", A) is not None and calls == ["coder"]            # round 1: Coder
fx2.fix_once("style.css", A)                                                      # same failures: switch
fx2.fix_once("style.css", A)
assert calls.count("reviewer") == 1, calls
calls.clear()
fx2.fix_once("style.css", A)
assert calls == [], "nothing left for this file while the same checks keep failing"
fx2.fix_once("style.css", B)                       # the failures CHANGED: the ladder starts again, bounded
assert calls == ["coder"], calls
for _ in range(6):                                 # ping-pong between two checks cannot buy unlimited calls
    fx2.fix_once("style.css", A)
    fx2.fix_once("style.css", B)
assert fx2.refreshed["style.css"] == fixer.MAX_LADDER_REFRESH, fx2.refreshed
assert calls.count("coder") <= 1 + fixer.MAX_LADDER_REFRESH * fixer.MAX_CODER_EDITS, calls
print("fix ladder tests passed")

# ── a repeated verify attempt gets a fresh fix budget, and two dead attempts tell the Planner to stop ──────────
import agent_core  # noqa: E402
from plan import Plan as _P  # noqa: E402

vstep = _P.from_data({"complexity": "low", "reasoning": "r", "steps": [
    {"id": "s10", "title": "Verify in the browser", "instruction": "verify", "files": []}]}).steps[0]
vstep._fixer = "a spent fixer from the previous attempt"


class VUI:
    current_workspace_path = str(ws_with(".a{color:red}\n"))
    _stop_requested = False
    verify_state, design_ctx = {}, {"visual": True}

    def log_terminal(self, text, tag=""):
        vlogs.append(text)


vlogs, routed = [], []
agent_core._engine_build = lambda ui, ws: [lint.Finding("style.css", 1, "contrast 1.9:1 (needs 3.0:1)")]
agent_core._route_fixes = lambda *a, **k: routed.append(1) is None and False   # nothing can be fixed
r1 = agent_core._run_verify_step_inner(VUI(), "goal", "Web Design", None, vstep, agent_core.RunState())
assert r1["ok"] is False and vstep._fixer is None, "the spent fixer is dropped at the start of an attempt"
assert "cannot help" not in r1["reason"], "the first dead attempt says nothing special"
r2 = agent_core._run_verify_step_inner(VUI(), "goal", "Web Design", None, vstep, agent_core.RunState())
assert "cannot help" in r2["reason"] and "REWRITES" in r2["reason"], r2["reason"][-300:]
assert any("re-running this step cannot help" in m for m in vlogs)
# an attempt in which a file DID change is not "stuck", even when the same checks still fail afterwards
agent_core._route_fixes = lambda ui, goal, plan, step, findings, st: setattr(step, "_fix_progress", True) or False
r3 = agent_core._run_verify_step_inner(VUI(), "goal", "Web Design", None, vstep, agent_core.RunState())
assert "cannot help" not in r3["reason"]
print("verify attempt budget tests passed")
