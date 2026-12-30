"""The Planner for a Claude Code build: no needless rejection, no minutes of hidden reasoning, a short plan."""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import agent_core  # noqa: E402
import providers  # noqa: E402
from plan import Plan, PlanError  # noqa: E402

DATA = {"complexity": "high", "reasoning": "r", "steps": [
    {"id": "s1", "title": "Server skeleton", "instruction": "Express app with a health route.", "files": ["server/app.js"]},
    {"id": "s4", "title": "API routes", "instruction": "Create the task routes.", "files": ["server/routes/tasks.js", "server/app.js"]}]}


def test_a_file_shared_by_two_steps_is_noted_for_claude_code_and_refused_elsewhere():
    p = Plan.from_data(DATA, shared_files=True)
    assert "server/app.js from step s1" in p.steps[1].instruction and "keep what is already there" in p.steps[1].instruction
    assert "(Update" not in p.steps[0].instruction
    with pytest.raises(PlanError):
        Plan.from_data(DATA)


def _provider(base):
    return providers.OpenAICompatProvider(providers.ProviderConfig("x", "X", "openai", base), "")


def test_reasoning_is_switched_off_only_on_openrouter_and_only_when_asked():
    off, normal = providers.ChatOptions(think=False), providers.ChatOptions()
    assert _provider("https://openrouter.ai/api/v1")._payload("m", [], off, True)["reasoning"] == {"enabled": False}
    assert "reasoning" not in _provider("https://openrouter.ai/api/v1")._payload("m", [], normal, True)
    assert "reasoning" not in _provider("https://inference.freepi.ai/v1")._payload("m", [], off, True)


def test_a_model_that_must_reason_is_asked_again_without_the_switch():
    p, sent, refuse = _provider("https://openrouter.ai/api/v1"), [], [1]

    def request(*a, **k):
        sent.append(k["json"])
        if len(sent) <= refuse[0]:
            raise providers.ProviderError("bad_request", "Reasoning is mandatory for this endpoint", 400)
        return "ok"
    p._request = request
    assert p._post("m", [], providers.ChatOptions(think=False), True) == "ok"
    assert sent[0]["reasoning"] == {"enabled": False} and sent[1]["reasoning"] == {"effort": "low"}
    sent.clear()
    refuse[0] = 2
    assert p._post("m", [], providers.ChatOptions(think=False, json_mode=True), True) == "ok"
    assert "reasoning" not in sent[2] and "response_format" not in sent[2]


def test_only_the_claude_code_plan_is_fast_and_compact(tmp_path, monkeypatch):
    from coding_engine import spec
    seen = []

    def plan(ui, *a):
        seen.append((ui.plan_fast, ui.plan_compact))
        raise agent_core.PlannerFailed({}, "stop here")
    monkeypatch.setattr(agent_core, "generate_plan", plan)
    ui = SimpleNamespace(current_workspace_path=str(tmp_path))
    goal = "A task manager: React, Express and MongoDB"
    spec.build(ui, goal, "Full-stack app", engine="claude_code")
    spec.build(ui, goal, "Full-stack app", engine="tandem")
    assert seen[0] == (True, "app") and not any(seen[1])
    assert not ui.plan_fast and not ui.plan_compact
    assert agent_core._planner_speed(SimpleNamespace(plan_fast=True)) == {"think": False}
    assert agent_core._planner_speed(SimpleNamespace()) == {}


def test_freepi_wait_is_explained():
    from coding_engine.monitor_bridge import MonitorBridge
    assert "one piece" in MonitorBridge("t", cloud=True, provider="freepi").wait[1]
    assert MonitorBridge("t", cloud=True, provider="openrouter").wait[1] == "waiting for the model"
