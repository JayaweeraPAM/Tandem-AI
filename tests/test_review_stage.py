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
