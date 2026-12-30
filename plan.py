"""Plan data model for Tandem AI: steps decided by the Planner, plus the plan
operations the Planner may return while a run is in progress.

Pure data + validation, no UI and no network, so it is easy to test.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

COMPLEXITIES = ("low", "medium", "high")
PENDING, ACTIVE, DONE, DROPPED, FAILED = "pending", "active", "done", "dropped", "failed"
SUPERSEDED = "superseded"                 # replaced by revised / split steps: shown struck through, never run
OPEN_STATUSES = (PENDING, ACTIVE, FAILED)     # work still to do
OP_NAMES = ("add_step", "split_step", "drop_step", "reorder", "mark_done", "continue", "done")


class PlanError(ValueError):
    """The Planner's JSON was malformed or did not match the schema."""


@dataclass
class Step:
    id: str
    title: str
    instruction: str = ""
    files: List[str] = field(default_factory=list)
    acceptance_check: str = ""
    depends_on: List[str] = field(default_factory=list)
    status: str = PENDING
    attempts: int = 0
    note: str = ""
    replans: int = 0          # Planner reviews that left this step failed

    def to_dict(self) -> dict:
        return {"id": self.id, "title": self.title, "files": self.files,
                "instruction": self.instruction, "acceptance_check": self.acceptance_check,
                "depends_on": self.depends_on}


def extract_json(text: str) -> dict:
    """Pull one JSON object out of a model reply (fences, <think> blocks, prose)."""
    t = (text or "").strip()
    if "</think>" in t:
        t = t.split("</think>")[-1].strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t.strip(), flags=re.I)
    a, b = t.find("{"), t.rfind("}")
    if a == -1:
        raise PlanError("reply contained no JSON object")
    try:
        if b <= a:
            raise ValueError("the reply was cut off before the closing brace")
        data = json.loads(t[a:b + 1])
    except ValueError as e:
        import json_repair                  # trailing commas, raw newlines, unescaped quotes, a cut-off ending
        data = json_repair.repair(t[a:])
        if data is None:
            raise PlanError(f"invalid JSON: {e}")
    if not isinstance(data, dict):
        raise PlanError("top-level JSON value must be an object")
    return data


def _str_list(v) -> List[str]:
    if isinstance(v, str):
        return [v] if v.strip() else []
    if isinstance(v, (list, tuple)):
        return [str(x).strip() for x in v if str(x).strip()]
    return []


class Plan:
    def __init__(self, steps: List[Step], complexity: str = "medium", reasoning: str = ""):
        self.steps: List[Step] = steps
        self.complexity = complexity if complexity in COMPLEXITIES else "medium"
        self.reasoning = reasoning
        self.summary = ""             # set by the Planner's final `done`
        self.finished = False
        self.generic = False          # True for the built-in fallback plan
        self.sections: List[dict] = []   # [{"name", "components": [React Bits ids]}]
        self.edited = False           # True once the user changed it in review
        self._n = 0
        used = {s.id for s in steps}
        for s in steps:
            self._n = max(self._n, _num(s.id))
        self._used = used

    # -- construction -----------------------------------------------------
    @classmethod
    def from_data(cls, data: dict, shared_files: bool = False) -> "Plan":
        """Validate the Planner's creation reply. Raises PlanError with a message
        precise enough to hand back to the model for its one retry.

        `shared_files`: one coder with the whole spec in view builds everything (Claude Code), so a file named in
        two steps is normal (server/app.js mounts each new route) and is noted in the later step, not refused."""
        raw = data.get("steps")
        if not isinstance(raw, list) or not raw:
            raise PlanError('"steps" must be a non-empty array')
        steps, seen = [], set()
        for i, item in enumerate(raw, 1):
            if not isinstance(item, dict):
                raise PlanError(f"steps[{i - 1}] must be an object")
            title = str(item.get("title") or "").strip()
            instr = str(item.get("instruction") or "").strip()
            if not title:
                raise PlanError(f'steps[{i - 1}] is missing "title"')
            if not instr:
                # a compact plan may leave it out: the title (and check) say what the step delivers. Rejecting it
                # cost a full re-plan, and the retry came back with a different design.
                acc = str(item.get("acceptance_check") or "").strip()
                instr = title + (f". Done when: {acc}" if acc else "")
            sid = str(item.get("id") or f"s{i}").strip()
            if sid in seen:
                raise PlanError(f'duplicate step id "{sid}"')
            seen.add(sid)
            steps.append(Step(sid, title, instr, _str_list(item.get("files")),
                              str(item.get("acceptance_check") or "").strip(),
                              _str_list(item.get("depends_on"))))
        ids = {s.id for s in steps}
        for s in steps:
            bad = [d for d in s.depends_on if d not in ids or d == s.id]
            if bad:
                raise PlanError(f'step "{s.id}" depends_on unknown/self id(s): {bad}')
        comp = str(data.get("complexity") or "").strip().lower()
        if comp not in COMPLEXITIES:
            raise PlanError('"complexity" must be one of low|medium|high')
        reasoning = str(data.get("reasoning") or "").strip()
        if not reasoning:
            raise PlanError('"reasoning" is required (2-3 sentences)')
        plan = cls(steps, comp, reasoning)
        if shared_files:
            plan.note_shared_files()
        else:
            plan.check_integrity()
        return plan

    @classmethod
    def from_lines(cls, lines: List[str], complexity="low", reasoning="",
                   generic=False) -> "Plan":
        steps = []
        for i, line in enumerate(lines, 1):
            text = re.sub(r"^\s*\d+[.)]\s*", "", line).strip()
            steps.append(Step(f"s{i}", text.split(". ")[0][:80] or text[:80], text))
        p = cls(steps, complexity, reasoning)
        p.generic = generic
        return p

    # -- queries ----------------------------------------------------------
    def get(self, sid: str) -> Optional[Step]:
        return next((s for s in self.steps if s.id == str(sid)), None)

    def index_of(self, sid: str) -> int:
        return next((i for i, s in enumerate(self.steps) if s.id == str(sid)), -1)

    # -- integrity: one step writes a given file, unless the second is an explicit append/modify ---------
    APPEND_RX = re.compile(r"\b(append|modify|extend|update|add to|additional)\b", re.IGNORECASE)

    def file_conflicts(self, new_steps, ignore=()) -> List[str]:
        """Problems if `new_steps` were added next to the open steps (empty list = fine)."""
        open_ = [s for s in self.steps if s.status in (PENDING, ACTIVE, FAILED) and s.id not in ignore
                 and s not in new_steps]
        out = []
        pool = list(open_)
        for st in new_steps:
            for f in st.files:
                for other in pool:
                    if f in other.files and not (self.APPEND_RX.search(st.title + " " + st.instruction)
                                                 and st.title != other.title):
                        out.append(f'{f} is already written by step {other.id} ("{other.title[:50]}"); '
                                   "write each file once: fold this into that step, or make this an explicit "
                                   "append/modify step with a different scope")
            pool.append(st)
        return out

    def check_integrity(self) -> None:
        pend = [s for s in self.steps if s.status in (PENDING, ACTIVE, FAILED)]
        probs = []
        seen = {}
        for st in pend:
            for f in st.files:
                if f in seen and not (self.APPEND_RX.search(st.title + " " + st.instruction)
                                      and st.title != seen[f].title):
                    probs.append(f'{f} is written by both step {seen[f].id} and step {st.id}; write each file once '
                                 "(or make the later one an explicit append/modify step)")
                seen.setdefault(f, st)
        if probs:
            raise PlanError("; ".join(probs[:3]))

    def note_shared_files(self) -> None:
        first = {}
        for st in self.steps:
            again = [f for f in st.files if f in first]
            if again and not self.APPEND_RX.search(st.title + " " + st.instruction):
                st.instruction = st.instruction.rstrip() + " (Update " + ", ".join(
                    f"{f} from step {first[f]}" for f in again) + "; keep what is already there.)"
            for f in st.files:
                first.setdefault(f, st.id)

    def open_steps(self) -> List[Step]:
        return [s for s in self.steps if s.status in OPEN_STATUSES]

    def counts(self) -> Dict[str, int]:
        c = {k: 0 for k in (PENDING, ACTIVE, DONE, DROPPED, FAILED, SUPERSEDED)}
        for s in self.steps:
            c[s.status] += 1
        return c

    def live_count(self) -> int:
        """Steps that count toward 'the Planner chose N steps' (dropped ones don't)."""
        return sum(1 for s in self.steps if s.status not in (DROPPED, SUPERSEDED))

    def next_runnable(self) -> Optional[Step]:
        """First open step whose dependencies are all done or dropped."""
        finished = {s.id for s in self.steps if s.status in (DONE, DROPPED, SUPERSEDED)}
        for s in self.steps:
            if s.status in (PENDING, FAILED) and all(d in finished for d in s.depends_on):
                return s
        return None

    def all_done(self) -> bool:
        return not self.open_steps()

    def to_lines(self) -> List[str]:
        return [f"{i}. {s.title}: {s.instruction}" for i, s in enumerate(
            [s for s in self.steps if s.status not in (DROPPED, SUPERSEDED)], 1)]

    def state_text(self, width: int = 110) -> str:
        out = [f"PLAN STATE (complexity: {self.complexity}; {self.live_count()} steps)"]
        for s in self.steps:
            dep = f"  (after {', '.join(s.depends_on)})" if s.depends_on else ""
            fail = f"  [attempts: {s.attempts}]" if s.attempts and s.status != DONE else ""
            out.append(f"[{s.status}] {s.id} {s.title[:width]}{dep}{fail}")
        return "\n".join(out)

    # -- user edits (review mode) ------------------------------------------
    def move(self, sid: str, delta: int) -> bool:
        i = self.index_of(sid)
        j = i + delta
        if i < 0 or not 0 <= j < len(self.steps):
            return False
        self.steps[i], self.steps[j] = self.steps[j], self.steps[i]
        self.edited = True
        return True

    def delete(self, sid: str) -> bool:
        i = self.index_of(sid)
        if i < 0:
            return False
        del self.steps[i]
        for s in self.steps:
            s.depends_on = [d for d in s.depends_on if d != str(sid)]
        self.edited = True
        return True

    def add_blank(self, after: Optional[str] = None) -> Step:
        st = Step(self._new_id(), "New step", "")
        at = self.index_of(after) + 1 if after and self.get(after) else len(self.steps)
        self.steps.insert(at, st)
        self.edited = True
        return st

    def finalize_user_edits(self) -> None:
        """Tidy a hand-edited plan: drop blank steps, default empty instructions to the
        title, and make the list order authoritative (a dependency on a step that is
        now later in the list, or gone, is removed so the step can actually run)."""
        self.steps = [s for s in self.steps if s.title.strip() or s.instruction.strip()]
        for s in self.steps:
            s.title = s.title.strip() or s.instruction.strip()[:60]
            s.instruction = s.instruction.strip() or s.title
            s.acceptance_check = s.acceptance_check.strip()
        before = set()
        for s in self.steps:
            s.depends_on = [d for d in s.depends_on if d in before]
            before.add(s.id)

    # -- operations -------------------------------------------------------
    def _new_id(self) -> str:
        while True:
            self._n += 1
            sid = f"s{self._n}"
            if sid not in self._used:
                self._used.add(sid)
                return sid

    def _make_step(self, item: dict) -> Step:
        if not isinstance(item, dict) or not str(item.get("title") or "").strip():
            raise PlanError("new step needs a title")
        title = str(item["title"]).strip()
        instr = str(item.get("instruction") or "").strip() or title
        return Step(self._new_id(), title, instr, _str_list(item.get("files")),
                    str(item.get("acceptance_check") or "").strip(),
                    [d for d in _str_list(item.get("depends_on")) if self.get(d)])

    def apply_ops(self, ops) -> List[Tuple[str, str]]:
        """Apply Planner operations in order. Returns (kind, message) log entries.
        Invalid operations are skipped and reported as ('rejected', why), never raised."""
        log: List[Tuple[str, str]] = []
        if isinstance(ops, dict):
            ops = [ops]
        for op in ops or []:
            try:
                log.extend(self._apply_one(op))
            except PlanError as e:
                name = op.get("op", "?") if isinstance(op, dict) else "?"
                log.append(("rejected", f"{name}: {e}"))
        return log

    def _apply_one(self, op) -> List[Tuple[str, str]]:
        if not isinstance(op, dict) or op.get("op") not in OP_NAMES:
            raise PlanError("unknown operation")
        kind = op["op"]
        if kind == "continue":
            return [("continue", "Planner: continue")]
        if kind == "add_step":
            st = self._make_step(op.get("step") or op)
            replaces = str(op.get("replaces") or op.get("supersedes") or "")
            old = self.get(replaces) if replaces else None
            probs = self.file_conflicts([st], ignore=(old.id,) if old else ())
            if probs:
                raise PlanError(probs[0])
            if old is not None and old.status != DONE:
                old.status, old.note = SUPERSEDED, f"replaced by {st.id}"
                st.depends_on = list(dict.fromkeys(old.depends_on + st.depends_on))
                for o in self.steps:
                    if o.id != st.id and old.id in o.depends_on:
                        o.depends_on = [st.id if d == old.id else d for d in o.depends_on]
            after = op.get("after") or (old.id if old else None)
            at = self.index_of(after) + 1 if after and self.get(after) else len(self.steps)
            self.steps.insert(at, st)
            return [("add_step", f"Planner added step: {st.title}")]
        if kind == "split_step":
            tgt = self.get(op.get("id"))
            if tgt is None:
                raise PlanError(f'no step "{op.get("id")}"')
            if tgt.status == DONE:
                raise PlanError("cannot split a finished step")
            parts = [self._make_step(p) for p in (op.get("into") or [])]
            if len(parts) < 2:
                raise PlanError('"into" needs at least 2 steps')
            parts[0].depends_on = list(dict.fromkeys(tgt.depends_on + parts[0].depends_on))
            for prev, cur in zip(parts, parts[1:]):
                if prev.id not in cur.depends_on:
                    cur.depends_on.append(prev.id)
            probs = self.file_conflicts(parts, ignore=(tgt.id,))
            if probs:
                raise PlanError(probs[0])
            i = self.index_of(tgt.id)
            tgt.status, tgt.note = SUPERSEDED, "split into " + ", ".join(p.id for p in parts)
            self.steps[i + 1:i + 1] = parts            # the old step stays, struck through, and is never run
            for s in self.steps:                         # dependants now wait for the last part
                if s not in parts and tgt.id in s.depends_on:
                    s.depends_on = [parts[-1].id if d == tgt.id else d for d in s.depends_on]
            return [("split_step", f"Planner split step: {tgt.title} -> "
                                   + " | ".join(p.title for p in parts))]
        if kind == "drop_step":
            tgt = self.get(op.get("id"))
            if tgt is None:
                raise PlanError(f'no step "{op.get("id")}"')
            if tgt.status == DONE:
                raise PlanError("cannot drop a finished step")
            tgt.status, tgt.note = DROPPED, str(op.get("reason") or "").strip()
            why = f" ({tgt.note})" if tgt.note else ""
            return [("drop_step", f"Planner dropped step: {tgt.title}{why}")]
        if kind == "mark_done":
            tgt = self.get(op.get("id"))
            if tgt is None:
                raise PlanError(f'no step "{op.get("id")}"')
            tgt.status, tgt.note = DONE, str(op.get("note") or "").strip()
            return [("mark_done", f"Planner marked step done: {tgt.title}")]
        if kind == "reorder":
            order = [str(x) for x in (op.get("order") or [])]
            locked = [s for s in self.steps if s.status not in (PENDING, FAILED)]
            movable = {s.id: s for s in self.steps if s.status in (PENDING, FAILED)}
            if not any(o in movable for o in order):
                raise PlanError("reorder lists no movable step ids")
            first = [movable.pop(o) for o in order if o in movable]
            self.steps = locked + first + list(movable.values())
            return [("reorder", f"Planner reordered {len(first)} pending steps")]
        if kind == "done":
            open_ = self.open_steps()
            if open_:
                raise PlanError(f"{len(open_)} step(s) are still open: "
                                + ", ".join(s.id for s in open_[:5]))
            self.finished = True
            self.summary = str(op.get("summary") or "").strip()
            return [("done", self.summary or "Planner: done")]
        raise PlanError("unknown operation")  # pragma: no cover


def read_sections(data: dict) -> List[dict]:
    """The Planner's per-section component choices, normalised. Missing -> [] (the run then builds without
    React Bits). Accepts the shapes models actually send: a list of {"name","components"}, a {name: [ids]}
    map, a list of plain section names, "components" as one string / comma list / [{"id": ...}], and the
    list nested under design_brief. Raises PlanError only for content that cannot be read at all."""
    raw = data.get("sections")
    if raw is None and isinstance(data.get("design_brief"), dict):
        raw = data["design_brief"].get("sections")
    if raw is None or raw == "" or raw == {}:
        return []
    if isinstance(raw, dict):                                   # {"hero": ["aurora"], ...}
        raw = [{"name": k, "components": v} for k, v in raw.items()]
    if not isinstance(raw, list):
        raise PlanError('"sections" must be an array of {"name", "components"} objects')

    def ids(comps, i):
        if comps is None:
            return []
        if isinstance(comps, str):
            comps = [c for c in re.split(r"[,\s]+", comps) if c]
        if isinstance(comps, dict):
            comps = [comps]
        if not isinstance(comps, list):
            raise PlanError(f'sections[{i}].components must be an array of component id strings')
        out_ids = []
        for c in comps:
            if isinstance(c, dict):
                c = c.get("id") or c.get("component") or c.get("name") or ""
            if not isinstance(c, str):
                raise PlanError(f'sections[{i}].components must be an array of component id strings')
            if c.strip():
                out_ids.append(c.strip())
        return out_ids

    out = []
    for i, item in enumerate(raw):
        if isinstance(item, str):                              # just a section name
            item = {"name": item, "components": []}
        if not isinstance(item, dict):
            raise PlanError(f"sections[{i}] must be an object")
        comps = item.get("components", item.get("component", item.get("ids")))
        out.append({"name": str(item.get("name") or item.get("section") or f"section {i + 1}").strip(),
                    "components": ids(comps, i)})
    return out


def parse_ops_reply(text: str) -> Tuple[list, str]:
    """Replan reply -> (ops, note). Accepts {"ops":[...]} or a bare op object."""
    data = extract_json(text)
    ops = data.get("ops")
    if ops is None and "op" in data:
        ops = [data]
    if not isinstance(ops, list) or not ops:
        raise PlanError('"ops" must be a non-empty array')
    for o in ops:
        if not isinstance(o, dict) or o.get("op") not in OP_NAMES:
            raise PlanError(f"unknown op {o.get('op') if isinstance(o, dict) else o!r}; "
                            f"allowed: {', '.join(OP_NAMES)}")
    return ops, str(data.get("note") or "").strip()


def _num(sid: str) -> int:
    m = re.search(r"(\d+)$", str(sid))
    return int(m.group(1)) if m else 0
