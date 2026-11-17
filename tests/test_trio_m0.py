"""Trio M0: every schema validates its few-shot example; malformed output gives a quotable error; the Coder prompt
can never carry the goal, plan, wireframes or Planner text. Run: python tests/test_trio_m0.py"""
import inspect
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from trio import coder_prompt, schemas  # noqa: E402

# 1. every schema has an example and it validates
names = sorted(schemas.SCHEMAS)
ok = 0
for n in names:
    schemas.validate(n, schemas.example(n))
    ok += 1
assert ok == len(names) >= 16, (ok, len(names))

# 2. malformed output: precise errors, never a silent default
for bad, frag in (({"path": "a"}, "FileSpec.purpose"),
                  ({**schemas.example("FileSpec"), "must_contain": "x"}, "must be an array"),
                  ({**schemas.example("FileSpec"), "extra": 1}, "unknown fields")):
    try:
        schemas.validate("FileSpec", bad)
        raise AssertionError("accepted " + str(bad))
    except schemas.SchemaError as e:
        assert frag in str(e), str(e)
try:
    schemas.validate("FileReview", {"path": "a", "verdict": "fix"})
    raise AssertionError("fix without fixes accepted")
except schemas.SchemaError as e:
    assert "at least one fix" in str(e)
assert schemas.validate("FileSpec", "Sure! ```json\n" + json.dumps(schemas.example("FileSpec")) + "\n```")["path"] == "index.html"

# 3. Coder isolation: the builder has no way in for anything but the FileSpec, fixes and the current file
params = list(inspect.signature(coder_prompt.build).parameters)
assert params == ["filespec", "fixes", "current"], params
SENTINELS = ["GOAL-SENTINEL-7731", "PLAN-SENTINEL-4410", "WIREFRAME-SENTINEL-9902", "PLANNER-SENTINEL-1188"]
fs = schemas.example("FileSpec")
world = {"goal": SENTINELS[0], "plan": SENTINELS[1], "wireframes": SENTINELS[2], "planner_notes": SENTINELS[3],
         "filespec": fs}                                        # sibling objects present in the caller's scope
msgs = coder_prompt.build(world["filespec"])
msgs_fix = coder_prompt.build(fs, ["style.css:1 x"], "<html></html>")
text = json.dumps(msgs + msgs_fix)
leaks = [s for s in SENTINELS if s in text]
assert leaks == [], leaks
try:                                                            # smuggling extra fields into the FileSpec is refused
    coder_prompt.build({**fs, "goal": SENTINELS[0]})
    raise AssertionError("FileSpec with a goal field accepted")
except schemas.SchemaError:
    pass
src = inspect.getsource(coder_prompt)
for word in ("goal", "plan", "wireframe", "planner"):
    assert f"import {word}" not in src and f"{word}(" not in src.split("\"\"\"", 2)[-1], word
assert [m["role"] for m in msgs] == ["system", "user"]
assert "ONLY the complete contents of `index.html`" in msgs[1]["content"]
assert "FIX THESE" in msgs_fix[1]["content"] and "<html></html>" in msgs_fix[1]["content"]
print(f"trio m0 tests passed ({ok}/{len(names)} schema examples, 0 sentinel leaks)")
