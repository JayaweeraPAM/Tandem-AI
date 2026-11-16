"""Plan operations: add_step, split_step, drop_step, reorder, mark_done, continue, done.
Run: python tests/test_plan_ops.py"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from plan import Plan, PlanError, parse_ops_reply  # noqa: E402


def mk():
    return Plan.from_data({"complexity": "medium", "reasoning": "r", "steps": [
        {"id": "s1", "title": "One", "instruction": "do one"},
        {"id": "s2", "title": "Two", "instruction": "do two", "depends_on": ["s1"]},
        {"id": "s3", "title": "Three", "instruction": "do three", "depends_on": ["s2"]}]})


p = mk()
assert p.next_runnable().id == "s1"                       # dependencies respected
p.steps[0].status = "done"
assert p.next_runnable().id == "s2"

# add_step after a given step gets a fresh unique id and a card-ready message
log = p.apply_ops([{"op": "add_step", "after": "s2",
                    "step": {"title": "Fix mobile nav overflow", "instruction": "fix it"}}])
assert log == [("add_step", "Planner added step: Fix mobile nav overflow")], log
assert [s.title for s in p.steps] == ["One", "Two", "Fix mobile nav overflow", "Three"]
assert len({s.id for s in p.steps}) == 4

# split_step: dependants wait for the last part, parts chain
p = mk()
log = p.apply_ops([{"op": "split_step", "id": "s2", "into": [
    {"title": "2a", "instruction": "a"}, {"title": "2b", "instruction": "b"}]}])
assert log[0][0] == "split_step" and [s.title for s in p.steps if s.status != "superseded"] == ["One", "2a", "2b", "Three"]
assert p.get("s2").status == "superseded"                      # the old step stays, struck through, never run
a, b = [s for s in p.steps if s.title in ("2a", "2b")]
assert a.depends_on == ["s1"] and b.depends_on == [a.id]
assert p.get("s3").depends_on == [b.id]

# split of a finished step / single part are rejected, not raised
p = mk()
p.steps[0].status = "done"
log = p.apply_ops([{"op": "split_step", "id": "s1", "into": [{"title": "x"}, {"title": "y"}]},
                   {"op": "split_step", "id": "s2", "into": [{"title": "only"}]}])
assert [k for k, _ in log] == ["rejected", "rejected"], log

# drop_step
p = mk()
log = p.apply_ops([{"op": "drop_step", "id": "s3", "reason": "not needed"}])
assert log == [("drop_step", "Planner dropped step: Three (not needed)")]
assert p.get("s3").status == "dropped" and p.live_count() == 2
assert p.apply_ops([{"op": "drop_step", "id": "s9"}])[0][0] == "rejected"

# mark_done
p = mk()
assert p.apply_ops([{"op": "mark_done", "id": "s1", "note": "already there"}])[0][0] == "mark_done"
assert p.get("s1").status == "done"

# reorder moves only pending steps; finished ones keep their place at the front
p = mk()
p.steps[0].status = "done"
p.apply_ops([{"op": "reorder", "order": ["s3", "s2"]}])
assert [s.id for s in p.steps] == ["s1", "s3", "s2"]
assert p.apply_ops([{"op": "reorder", "order": ["nope"]}])[0][0] == "rejected"

# continue is a no-op
p = mk()
before = [s.to_dict() for s in p.steps]
assert p.apply_ops([{"op": "continue"}]) == [("continue", "Planner: continue")]
assert [s.to_dict() for s in p.steps] == before

# done: refused while steps are open, accepted when everything is finished
p = mk()
assert p.apply_ops([{"op": "done", "summary": "x"}])[0][0] == "rejected" and not p.finished
for s in p.steps:
    s.status = "done"
log = p.apply_ops([{"op": "done", "summary": "Built and verified"}])
assert log == [("done", "Built and verified")] and p.finished and p.summary == "Built and verified"

# a bad op never raises
assert p.apply_ops([{"op": "explode"}, "junk", None])[0][0] == "rejected"

# parse_ops_reply
ops, note = parse_ops_reply('```json\n{"ops":[{"op":"continue"}],"note":"fine"}\n```')
assert ops == [{"op": "continue"}] and note == "fine"
assert parse_ops_reply('{"op":"continue"}')[0] == [{"op": "continue"}]
for bad in ('{"ops":[]}', '{"ops":[{"op":"nope"}]}', "no json"):
    try:
        parse_ops_reply(bad)
        raise SystemExit("accepted: " + bad)
    except PlanError:
        pass
print("plan ops tests passed")

# ── user edits (review mode) ──
p = mk()
assert p.move("s3", -1) and [s.id for s in p.steps] == ["s1", "s3", "s2"] and p.edited
assert p.get("s3").depends_on == ["s2"]                        # now a forward reference
p.finalize_user_edits()                                         # list order is authoritative
assert p.get("s3").depends_on == [] and p.next_runnable().id == "s1"
assert not p.move("s1", -1) and not p.move("s2", 1)            # at the edges: no-op
assert p.delete("s2") and [s.id for s in p.steps] == ["s1", "s3"]
assert all("s2" not in s.depends_on for s in p.steps)           # deleted ids are scrubbed
st = p.add_blank(after="s1")
st.title, st.instruction = "  Extra  ", ""
p.steps.append(__import__("plan").Step("zz", "", ""))          # a blank step the user never filled in
p.finalize_user_edits()
assert [s.title for s in p.steps] == ["One", "Extra", "Three"]
assert p.get(st.id).instruction == "Extra"                      # empty instruction defaults to title
assert len({s.id for s in p.steps}) == 3
print("plan edit tests passed")
