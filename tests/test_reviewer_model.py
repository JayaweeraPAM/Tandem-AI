"""Picking a provider/model for the Reviewer must stick, not snap back to "Same as Planner".

Run: python tests/test_reviewer_model.py
"""
import os
import sys
import tempfile

os.environ["APPDATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import llm  # noqa: E402
import settings  # noqa: E402
import webbridge  # noqa: E402

S = settings.get()
S.set_role("planner", provider="openrouter", model="openai/gpt-oss-120b", use_planner=False)
S.set_role("reviewer", provider="ollama", model="", use_planner=True)

api = webbridge.Api.__new__(webbridge.Api)          # no UI / server needed for role plumbing
api._default_model = lambda pid: {"ollama": "qwen2.5-coder:7b", "nim": "nemotron"}.get(pid, "")


def reviewer():
    return next(a for a in api.agents() if a["role"] == "reviewer")


# ── default: the Reviewer follows the Planner ───────────────────────────────────────────
assert reviewer()["same_as_planner"] is True
assert llm.resolve_role("reviewer")["model"] == "openai/gpt-oss-120b"

# ── the bug: choosing a provider alone used to leave model empty, which resolve_role
#    reads as "follow the Planner", so the row snapped back to Same as Planner ──────────
r = api.set_role("reviewer", "ollama", "")
assert r["ok"] is True, r
rv = reviewer()
assert rv["same_as_planner"] is False, "picking a provider must leave Same as Planner"
assert rv["provider"] == "ollama" and rv["model"] == "qwen2.5-coder:7b", rv
assert S.role("reviewer")["use_planner"] is False
assert llm.resolve_role("reviewer")["model"] == "qwen2.5-coder:7b"

# ── an explicit model still wins, and switching provider re-defaults the model ──────────
api.set_role("reviewer", "ollama", "llama3.1:8b")
assert reviewer()["model"] == "llama3.1:8b"
api.set_role("reviewer", "nim", "")
assert (reviewer()["provider"], reviewer()["model"]) == ("nim", "nemotron")
# same provider again, no model: keep the one already chosen
api.set_role("reviewer", "nim", "")
assert reviewer()["model"] == "nemotron"

# ── going back to Same as Planner works ─────────────────────────────────────────────────
api.set_role("reviewer", "", "", True)
assert reviewer()["same_as_planner"] is True
assert llm.resolve_role("reviewer")["model"] == "openai/gpt-oss-120b"

# ── a provider with no models at all: refuse with a message, never a silent snap-back ───
api._default_model = lambda pid: ""
r = api.set_role("reviewer", "ollama", "")
assert r["ok"] is False and "No models" in r["error"], r
assert reviewer()["same_as_planner"] is True, "settings must be left untouched on failure"

print("OK test_reviewer_model")
