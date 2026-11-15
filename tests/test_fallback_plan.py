"""Run: python tests/test_fallback_plan.py"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent_core import PlannerFailed, _fallback_plan, detect_stack  # noqa: E402

FW = re.compile(r"vite|react|npm|jsx|package\.json", re.I)


def has_fw(plan):
    return bool(FW.search(" ".join(plan)))


cases = [
    ("build a portfolio site in plain HTML/CSS/JS", "", "Web Design", False),
    ("build a portfolio site", "plain HTML, CSS and JS only", "Web Design", False),
    ("make a landing page", "no frameworks", "Web Design", False),
    ("make a landing page without any framework", "", "Web Design", False),
    ("make a landing page using vanilla JS", "", "Web Design", False),
    ("a static website for my cafe", "", "Web Design", False),
    ("landing page, no React", "", "Web Design", False),
    ("make a landing page (no frameworks) - maybe like a React app visually", "", "Web Design", False),
    ("plain HTML/CSS/JS todo page", "", "Write code", False),
    ("fix the login bug", "", "Fix bug", False),
    ("make a dashboard with React and Vite", "", "Web Design", True),
    ("make a store", "use react", "Web Design", True),
]
for goal, hints, gtype, expect_fw in cases:
    plan = _fallback_plan(goal, gtype, hints)
    assert has_fw(plan) == expect_fw, (goal, hints, plan)

# unspecified web goal: neutral plan, still no npm/vite/react steps
assert not has_fw(_fallback_plan("make a landing page", "Web Design", ""))
assert detect_stack("plain HTML/CSS/JS", "") == "static"
assert issubclass(PlannerFailed, Exception)
print("fallback plan tests passed")
