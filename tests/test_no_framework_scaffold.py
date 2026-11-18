"""A goal that rules frameworks out must never get the React/Vite scaffold.

Run: python tests/test_no_framework_scaffold.py
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import coder_assist  # noqa: E402

BREW = ("Build a complete, modern, and visually attractive website for a coffee shop called "
        "\"Brew Haven\". Use HTML, CSS, and vanilla JavaScript only. No React, frameworks, or "
        "libraries. Create exactly 3 files: index.html, style.css, script.js")


class _Step:
    def __init__(self, title, instruction):
        self.title, self.instruction = title, instruction


class _Plan:
    def __init__(self, steps):
        self.steps = steps


static_plan = _Plan([
    _Step("Create stylesheet with design tokens and font import", "write style.css"),
    _Step("Create HTML skeleton linking assets", "write index.html"),
    _Step("Implement interactive behavior in JavaScript", "write script.js"),
])

# 1. the goal from the bug report: frameworks named only to rule them out
assert coder_assist.detect_stack(BREW) == "static"
assert coder_assist.wants_react(BREW) is False
assert coder_assist.wants_react(BREW, static_plan) is False
# even with React Bits enabled by settings, an explicit "no frameworks" goal wins
assert coder_assist.wants_react(BREW, static_plan, {"use_rb": True}) is False
assert coder_assist.is_plain_web(BREW) is True

# 2. other ways of saying it
for g in ("landing page, no React", "portfolio in plain HTML/CSS/JS",
          "a static website for my cafe", "make a page without any frameworks"):
    assert coder_assist.wants_react(g) is False, g
    assert coder_assist.is_plain_web(g) is True, g

# 3. genuinely asking for a framework still scaffolds
for g in ("build a React dashboard", "a Vite + TSX admin panel"):
    assert coder_assist.wants_react(g) is True, g
    assert coder_assist.is_plain_web(g) is False, g
assert coder_assist.wants_react("build me a dashboard", None, {"use_rb": True}) is True

# 4. the scaffold itself is never written for the Brew Haven goal
with tempfile.TemporaryDirectory() as ws:
    root = Path(ws)
    if coder_assist.wants_react(BREW, static_plan):
        coder_assist.scaffold_react(root, BREW, static_plan)
    for junk in ("package.json", "vite.config.ts", "tsconfig.json", "src/App.tsx",
                 "src/main.tsx", "src/components/MotionGate.tsx", "src/lib/useMotionOk.ts"):
        assert not (root / junk).exists(), f"{junk} was scaffolded for a vanilla-JS goal"

print("OK test_no_framework_scaffold")
