"""A valid write must not loop: /order links are not files, no-change rewrites stop, a Reviewer decides.
Run: python tests/test_review_stage.py"""
import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_core  # noqa: E402
import llm  # noqa: E402
import step_check  # noqa: E402
from plan import Plan  # noqa: E402

NL = "\n"
PAGE = NL.join(["<!DOCTYPE html>", '<html lang="en">', "<head>", '<meta charset="UTF-8">', "<title>Kiln</title>", "</head>", "<body>",
                '<header><nav><a href="/order">Order</a><a href="menu">Menu</a></nav></header>', "<main><h1>Kiln</h1>",
                "<h2>Menu</h2></main>", "<footer>x</footer>", "</body>", "</html>", ""])
ws = Path(tempfile.mkdtemp())
(ws / "index.html").write_text(PAGE, encoding="utf-8")
step = Plan.from_data({"complexity": "low", "reasoning": "r", "steps": [{
    "id": "s1", "title": "index", "instruction": "Write index.html with header, main, footer.", "files": ["index.html"]}]}).steps[0]
assert not any("/order" in f or "menu" in f for f in step_check.check_html(ws, "index.html", step.instruction)), "routes are not files"
(ws / "index.html").write_text(PAGE.replace("</main>", '<img src="hero.png"></main>'), encoding="utf-8")
assert any("hero.png" in f for f in step_check.check_html(ws, "index.html", step.instruction)), "a missing image is still flagged"

assert llm.role_options({"model": "gpt-oss:20b"}, "ollama", "coder").think == "low"
print("review stage tests passed")

# ── a "tokens + reset" step is not asked for the whole stylesheet; the LAST style.css step gets the full list ──
from plan import Plan as _P  # noqa: E402
ws2 = Path(tempfile.mkdtemp())
classes = ["about", "about-copy", "about-media", "brand-blurb", "btn", "card-content", "copyright", "footer-contact",
           "hero-media", "menu-grid"]
(ws2 / "index.html").write_text("<!DOCTYPE html><html lang=\"en\"><head><title>K</title><link rel=\"stylesheet\" "
                                "href=\"style.css\"></head><body><header><nav><a href=\"#a\">A</a></nav></header><main>"
                                "<h1>Kiln</h1>" + "".join(f'<div class="{c}">x</div>' for c in classes)
                                + "<h2>About</h2></main><footer>f</footer></body></html>", encoding="utf-8")
(ws2 / "style.css").write_text(":root{--bg:#1a1210;--text:#f3e6d8}\n*,*::before{box-sizing:border-box}\n"
                               "body{margin:0;background:var(--bg);color:var(--text)}\n.container{max-width:1200px}\n",
                               encoding="utf-8")
pl = _P.from_data({"complexity": "low", "reasoning": "r", "steps": [
    {"id": "s2", "title": "Create style.css tokens, reset, and base utilities", "instruction": "tokens", "files": ["style.css"]},
    {"id": "s3", "title": "Append layout and component styles to style.css", "instruction": "append components",
     "files": ["style.css"]}]})
ok2, f2, _ = step_check.check_step(ws2, pl.steps[0], "landing page", plan=pl)
assert ok2, f2
ok3, f3, _ = step_check.check_step(ws2, pl.steps[1], "landing page", plan=pl)
assert not ok3 and all(c in " ".join(f3) for c in classes), f3   # ALL ten names at once, not the first eight
print("coverage deferral tests passed")
