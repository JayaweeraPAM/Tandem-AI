"""read_sections accepts the shapes Planners actually send; a missing list is not a plan failure.
Run: python tests/test_plan_sections.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from plan import PlanError, read_sections  # noqa: E402

std = [{"name": "Hero", "components": ["aurora", "split-text"]}]
assert read_sections({"sections": std}) == std
assert read_sections({}) == []                                       # the reported failure: field missing
assert read_sections({"sections": None}) == []
assert read_sections({"sections": {"Hero": ["aurora"]}}) == [{"name": "Hero", "components": ["aurora"]}]
assert read_sections({"sections": ["Hero", "Menu"]}) == [{"name": "Hero", "components": []},
                                                         {"name": "Menu", "components": []}]
assert read_sections({"sections": [{"name": "Hero", "components": "aurora, split-text"}]})[0]["components"] == \
    ["aurora", "split-text"]
assert read_sections({"sections": [{"section": "Hero", "components": [{"id": "aurora"}]}]}) == \
    [{"name": "Hero", "components": ["aurora"]}]
assert read_sections({"design_brief": {"sections": std}}) == std
for bad in ({"sections": 5}, {"sections": [3]}, {"sections": [{"name": "x", "components": [1]}]}):
    try:
        read_sections(bad)
        raise AssertionError(bad)
    except PlanError:
        pass

# parse_plan_reply: a plan without sections parses (React Bits is then switched off for the run)
import agent_core  # noqa: E402
ctx = {"use_rb": True, "allowed": ["aurora"], "budget": {"min": 1, "max": 3, "max_heavy": 1}}
reply = '{"complexity": "low", "reasoning": "One static page. Three files.", "steps": [{"id": "s1", "title": "Write index.html", "instruction": "x", "files": ["index.html"]}]}'
p = agent_core.parse_plan_reply(reply, ctx)
assert p.sections == [] and len(p.steps) == 1
try:                                                                 # an unknown id is still rejected
    agent_core.parse_plan_reply(reply[:-1] + ', "sections": [{"name": "Hero", "components": ["nope"]}]}', ctx)
    raise AssertionError("unknown id accepted")
except PlanError:
    pass
print("plan sections tests passed")
