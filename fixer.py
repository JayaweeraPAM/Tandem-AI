"""Per-file fix engine: cheap, targeted, never repeats itself.

For each file with failures (failures are grouped by the file they name; a multi-file list never goes to one call):
  1. deterministic autofix (autofix.py) - no model call
  2. the Coder edits the file with SEARCH/REPLACE blocks on an excerpt (about +-40 lines around the problem lines,
     the whole file when it is short) - at most MAX_CODER_EDITS calls per file per step
  3. if the failing set did not change (no progress) or the Coder produced no change, switch strategy: the Reviewer
     writes the patch itself (edits JSON, each item MUST name the file)
  4. otherwise give up on this file and report what is left (the caller escalates to the Planner)
Every applied edit is re-linted; an edit that adds lint errors to the file is reverted. A full-file reply that is
identical or almost identical (<2% different) to the current file is rejected as "no change" and never saved."""
from __future__ import annotations

import difflib
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import autofix
import lint

MAX_CODER_EDITS = 2           # Coder fix calls per file per step
MAX_LADDER_REFRESH = 2        # times the ladder may start again for one file, when the failures CHANGE
EDIT_MAX_TOKENS = 1600        # one fix round: enough for several blocks, incl. a thinking model's preamble
EXCERPT_RADIUS = 40
WHOLE_FILE_LINES = 120        # files this short are sent whole (still cheap: the reply is edits, not the file)
NEAR_IDENTICAL = 0.98

EDIT_RX = re.compile(r"<<<\s*EDIT\s+([^>\n]+?)\s*>>>(.*?)(?=<<<\s*EDIT|\Z)", re.S)
# The closing ">>>" is optional: small models often drop it on the last block or end with <<<END>>> / a fence.
BLOCK_RX = re.compile(r"<<<\s*SEARCH[ \t]*\n(.*?)\n?={3,7}[ \t]*\n(.*?)"
                      r"(?:\n?>>>[^\n]*|(?=\n?<<<\s*(?:SEARCH|EDIT|END))|\Z)", re.S)
GIT_RX = re.compile(r"<{5,7}\s*SEARCH[ \t]*\n(.*?)\n?={5,7}[ \t]*\n(.*?)\n?>{5,7}(?:\s*REPLACE)?", re.S)
# "Append" written as its own marker (<<<EMPTY / <<<APPEND / <<<ADD) instead of an empty SEARCH
APPEND_RX = re.compile(r"<<<\s*(?:EMPTY|APPEND|ADD)\b[^\n]*\n(.*?)"
                       r"(?:\n?>>>[^\n]*|(?=\n?<<<\s*(?:SEARCH|EDIT|END|EMPTY|APPEND|ADD))|\Z)", re.S)
TRAIL_JUNK = re.compile(r"(?:\n[ \t]*(?:```[\w-]*|<<<\s*END\s*>>>|>{1,3})[ \t]*)+\s*$")
EMPTY_WORDS = {"", "(empty)", "empty", "(none)", "none", "(nothing)", "<empty>", "(append)", "append"}


def _clean(s: str) -> str:
    return TRAIL_JUNK.sub("", "\n" + LINE_NO.sub("", s)).lstrip("\n").rstrip()


def _blocks(body: str) -> List[Tuple[str, str]]:
    body = re.sub(r"^[ \t]*```[\w-]*[ \t]*$", "", body, flags=re.M)     # fences around the blocks
    git = GIT_RX.findall(body)
    out = []
    for s, r in (git or BLOCK_RX.findall(body)):
        s = _clean(s)
        out.append(("" if s.strip().lower() in EMPTY_WORDS else s, _clean(r)))   # "(empty)" means append
    out += [("", _clean(r)) for r in APPEND_RX.findall(body)]
    return out


def _visible(reply: str) -> str:
    return (reply or "").split("</think>")[-1]


def has_edit_blocks(reply: str) -> bool:
    import file_mode
    return bool(file_mode.EDIT_REPLY_RX.search(_visible(reply)))


def apply_edit_reply(text: str, reply: str, rel: str) -> Tuple[str, int, int]:
    """Apply an edit-block reply to `text` (the current file). -> (new_text, applied, total)."""
    edits = parse_edits(reply, rel)
    if not edits:
        return text, 0, 0
    if rel.lower().endswith((".css", ".scss")):        # ".md\\:grid" (double-escaped) matches nothing in CSS
        edits = [(s, re.sub(r"\\\\(?=[:/.\[\]])", r"\\", r)) for s, r in edits]
    new, n = apply_edits(text, edits)
    return new, n, len(edits)
LINE_NO = re.compile(r"^\s*\d+\s*[|:]\s?", re.M)

EDIT_SYSTEM = ("You fix ONE file with small, exact edits. Reply ONLY with edit blocks, nothing else:\n"
               "<<<EDIT {rel}>>>\n<<<SEARCH\n(exact lines copied from the file, WITHOUT the line numbers)\n===\n"
               "(the replacement lines)\n>>>\n"
               "Use several SEARCH blocks for several places. Use an EMPTY SEARCH to append new code at the end. "
               "Do not rewrite the whole file. No explanations.")


@dataclass
class FileResult:
    rel: str
    fixed: bool = False
    notes: List[str] = field(default_factory=list)
    left: List[str] = field(default_factory=list)


def file_of(msg: str, files: List[str]) -> Optional[str]:
    m = re.match(r"\s*([\w./\\-]+\.[A-Za-z0-9]+)\s*[:(]", msg)
    if m and m.group(1) in files:
        return m.group(1)
    for f in files:
        if re.search(rf"(?<![\w-]){re.escape(f)}(?![\w-])", msg):
            return f
    return None


def group_by_file(fails: List[str], files: List[str]) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    for f in dict.fromkeys(fails):
        rel = file_of(f, files)
        if rel:
            out.setdefault(rel, []).append(f)
    return out


def issue_lines(rel: str, text: str, issues: List[str]) -> List[int]:
    lines = text.split("\n")
    nums = set()
    for msg in issues:
        for m in re.finditer(rf"{re.escape(rel)}:(\d+)", msg):
            nums.add(int(m.group(1)))
        for tok in set(re.findall(r"`([^`]{2,60})`", msg)) | set(re.findall(r"(?<![\w-])([.#][A-Za-z][\w-]{1,40})", msg)):
            core = tok.split("{")[0].strip()
            if len(core) < 3:
                continue
            for i, ln in enumerate(lines, 1):
                if core in ln:
                    nums.add(i)
    return sorted(n for n in nums if 1 <= n <= len(lines))


def excerpt(text: str, nums: List[int], radius: int = EXCERPT_RADIUS) -> str:
    lines = text.split("\n")
    if len(lines) <= WHOLE_FILE_LINES or not nums:
        keep = range(1, len(lines) + 1) if len(lines) <= WHOLE_FILE_LINES else \
            list(range(1, 31)) + list(range(max(31, len(lines) - 29), len(lines) + 1))
    else:
        s = set()
        for n in nums:
            s.update(range(max(1, n - radius), min(len(lines), n + radius) + 1))
        keep = sorted(s)
    out, prev = [], 0
    for n in keep:
        if prev and n != prev + 1:
            out.append("     ...")
        out.append(f"{n:4d}| {lines[n - 1]}")
        prev = n
    return "\n".join(out)


def parse_edits(reply: str, rel: str) -> List[Tuple[str, str]]:
    reply = _visible(reply)
    edits = []
    blocks = EDIT_RX.findall(reply)
    names = (rel.replace("\\", "/"), Path(rel).name)
    bodies = [b for f, b in blocks if f.strip().strip("`'\"").replace("\\", "/") in names] if blocks else [reply]
    for body in bodies:
        edits.extend(_blocks(body))
    return edits


CLOSED_BLOCK_RX = re.compile(r"\n[ \t]*(?:>{3,7}[^\n]*|<<<\s*END\s*>>>)[ \t]*(?=\n|$)")


def complete_blocks_only(reply: str) -> str:
    """The reply truncated to the end of its last CLOSED edit block.

    A reply that hit the output limit ends mid-block, but BLOCK_RX happily reads that partial
    text as a whole replacement: applying it drops the rest of the rule and leaves the file with
    unbalanced braces, which the write guard then reports as "your reply was cut off" about a
    file the model never sent. Returns '' when no block was closed (nothing safe to apply)."""
    ends = [m.end() for m in CLOSED_BLOCK_RX.finditer(_visible(reply))]
    return _visible(reply)[:ends[-1]] if ends else ""


def parse_edits_all(reply: str) -> Dict[str, List[Tuple[str, str]]]:
    """Edit blocks grouped by the file they name."""
    out: Dict[str, List[Tuple[str, str]]] = {}
    for f, body in EDIT_RX.findall(_visible(reply)):
        out.setdefault(f.strip().strip("`'\"").replace("\\", "/"), []).extend(_blocks(body))
    return out


def drop_noop_edits(edits: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """Edit blocks whose SEARCH and REPLACE are the same text change nothing. A small model sends
    these when it cannot see what to change; applying them 'succeeds' while the file stays broken,
    so the step burns its retries. Dropping them makes the round report no progress at once."""
    norm = lambda s: re.sub(r"\s+", " ", s or "").strip()        # noqa: E731
    return [(s, r) for s, r in edits if norm(s) != norm(r) or not norm(s)]


def apply_edits(text: str, edits: List[Tuple[str, str]]) -> Tuple[str, int]:
    applied = 0
    for search, repl in edits:
        if not search.strip():
            text = text.rstrip("\n") + "\n\n" + repl.strip("\n") + "\n"
            applied += 1
            continue
        if search in text:
            text = text.replace(search, repl, 1)
            applied += 1
            continue
        lines = text.split("\n")
        # whitespace-insensitive line match, then one that also ignores escaping backslashes and spacing inside
        # a line (".bg-black/40{" vs ".bg-black\/40 {": models drop or double the CSS escape)
        for norm in (lambda x: x.strip(), lambda x: re.sub(r"[\s\\]+", "", x)):
            want = [norm(ln) for ln in search.strip("\n").split("\n")]
            hit = next((i for i in range(len(lines) - len(want) + 1)
                        if [norm(ln) for ln in lines[i:i + len(want)]] == want), None)
            if hit is not None:
                lines[hit:hit + len(want)] = repl.strip("\n").split("\n")
                text = "\n".join(lines)
                applied += 1
                break
    return text, applied


def similarity(a: str, b: str) -> float:
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b, autojunk=False).quick_ratio() if max(len(a), len(b)) > 20000 else \
        difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def sha(t: str) -> str:
    return hashlib.sha1(t.encode("utf-8", "replace")).hexdigest()


class Fixer:
    """One instance per step. `check()` returns the current failing messages for the step (all files)."""

    def __init__(self, ws, files: List[str], check: Callable[[], List[str]], write: Callable[[str, str], bool],
                 coder: Callable[[list, int], dict], reviewer: Optional[Callable[[str], dict]],
                 log: Callable[[str], None], eff: dict, guidance: str = ""):
        self.ws, self.files, self.check, self.write = Path(ws), files, check, write
        self.coder, self.reviewer, self.log, self.eff = coder, reviewer, log, eff
        self.guidance = guidance                           # e.g. "do not touch :root: the engine owns the tokens"
        self.coder_edits: Dict[str, int] = {}

    def _bump(self, k, n=1):
        self.eff[k] = self.eff.get(k, 0) + n

    def _read(self, rel):
        try:
            return (self.ws / rel).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""

    def _errors(self, rel) -> int:
        return sum(1 for f in lint.lint_project(self.ws, only_files=[rel]) if f.sev == "error")

    def _mine(self, rel) -> List[str]:
        return group_by_file(self.check(), self.files).get(rel, [])

    def _apply(self, rel: str, new: str, who: str) -> bool:
        """Save `new` if it is a real change that does not add lint errors; revert otherwise."""
        cur = self._read(rel)
        if sha(new) == sha(cur):
            self._bump("identical_regenerations_rejected")
            self.log(f"{who}: no change to {rel} (identical) - rejected, not saved")
            return False
        before_err = self._errors(rel)
        exact_edit = who != "Coder rewrite"            # engine-applied edits may remove code; rewrites may not
        if not self.write(rel, new, exact_edit):
            return False
        if self._errors(rel) > before_err:
            self.write(rel, cur, True)
            self._bump("edits_reverted")
            self.log(f"{who}: the edit to {rel} added lint errors - reverted")
            return False
        return True

    def _coder_edit(self, rel: str, issues: List[str]) -> bool:
        text = self._read(rel)
        nums = issue_lines(rel, text, issues)
        user = (f"FILE {rel} (line numbers are for reference only):\n{excerpt(text, nums)}\n\nFIX ALL OF THESE:\n"
                + "\n".join(f"{i}. {x}" for i, x in enumerate(issues, 1))
                + (f"\n\n{self.guidance}" if self.guidance else ""))
        msgs = [{"role": "system", "content": EDIT_SYSTEM.format(rel=rel)}, {"role": "user", "content": user}]
        self._bump("coder_fix_calls")
        data = self.coder(msgs, EDIT_MAX_TOKENS)
        if "error" in data:
            self.log(f"coder error while fixing {rel}: {data['error']}")
            return False
        reply = data.get("response") or ""
        if data.get("done_reason") == "length":          # cut off mid-block: keep only the closed blocks
            kept = complete_blocks_only(reply)
            self._bump("edits_truncated")
            self.log(f"Coder reply for {rel} hit the {EDIT_MAX_TOKENS}-token limit; "
                     + (f"applying only the {len(parse_edits(kept, rel))} complete block(s)" if kept
                        else "no edit block was finished - nothing applied"))
            reply = kept
        edits = parse_edits(reply, rel)
        if not edits:                                  # the edit names ANOTHER file (the right place for the fix)
            for other, oe in parse_edits_all(reply).items():
                target = next((f for f in self.files if f == other or Path(f).name == other), None)
                if target and target != rel and oe:
                    new, n = apply_edits(self._read(target), oe)
                    self.log(f"Coder edit (for {target}, where this fix belongs): {n}/{len(oe)} block(s) applied")
                    return n > 0 and self._apply(target, new, "Coder edit")
        if edits:
            kept = drop_noop_edits(edits)
            if len(kept) < len(edits):
                self._bump("edits_noop")
                self.log(f"Coder edit for {rel}: {len(edits) - len(kept)} block(s) replaced text with itself "
                         f"- ignored")
            edits = kept
        if edits:
            new, n = apply_edits(text, edits)
            self.log(f"Coder edit for {rel}: {n}/{len(edits)} block(s) applied")
            if not n:
                self._bump("edits_unmatched")
                self.log(f"Coder edit for {rel}: the SEARCH text matched nothing in the file - not saved")
            return n > 0 and self._apply(rel, new, "Coder edit")
        if has_edit_blocks(reply):                     # edit markers we could not read: never save them as the file
            self._bump("edits_unreadable")
            self.log(f"Coder reply for {rel} had edit markers but no readable SEARCH/=== block - not saved")
            return False
        import file_mode                                # a full file came back instead of edits
        body, how = file_mode.salvage(reply, rel)
        if not body:
            self.log(f"Coder reply for {rel} had no edit blocks and no file")
            return False
        if similarity(body, text) >= NEAR_IDENTICAL:
            self._bump("identical_regenerations_rejected")
            self.log(f"Coder rewrote {rel} with <2% change - rejected as no change, not saved")
            return False
        self._bump("full_rewrites")
        return self._apply(rel, body, "Coder rewrite")

    def _reviewer_patch(self, rel: str, issues: List[str]) -> bool:
        if not self.reviewer:
            return False
        text = self._read(rel)
        prompt = (f"You are the code Reviewer. Write the exact patch for {rel} that fixes these problems. They are "
                  "measured facts from the engine (do not argue with them).\n"
                  + "\n".join(f"- {x}" for x in issues)
                  + f"\n\nFILE {rel}:\n{excerpt(text, issue_lines(rel, text, issues))}\n\n"
                  'Reply ONLY JSON: {"edits": [{"file": "' + rel + '", "search": "<exact existing lines, no line '
                  'numbers; empty to append>", "replace": "<new lines>"}]}'
                  + (f"\n{self.guidance}" if self.guidance else ""))
        self._bump("reviewer_calls")
        data = self.reviewer(prompt)
        self._bump("tokens_in.reviewer", int(data.get("prompt_eval_count") or 0))
        self._bump("tokens_out.reviewer", int(data.get("eval_count") or 0))
        if "error" in data:
            self.log(f"Reviewer unavailable ({str(data['error'])[:80]}); continuing without it")
            return False
        m = re.search(r"\{.*\}", data.get("response") or "", re.S)
        try:
            items = (json.loads(m.group(0)).get("edits") if m else None) or []
        except ValueError:
            items = []
        good = [(i.get("search") or "", i.get("replace") or "") for i in items
                if isinstance(i, dict) and (i.get("file") or "").strip() in (rel, Path(rel).name)]
        if len(good) < len(items):
            self.log(f"Reviewer: {len(items) - len(good)} fix item(s) without a matching `file` were rejected")
        if not good:
            return False
        new, n = apply_edits(text, [(LINE_NO.sub("", s), LINE_NO.sub("", r)) for s, r in good])
        self.log(f"Reviewer patch for {rel}: {n}/{len(good)} edit(s) applied")
        return n > 0 and self._apply(rel, new, "Reviewer patch")

    def fix_file(self, rel: str, issues: List[str]) -> FileResult:
        res = FileResult(rel)
        notes = autofix.fix_file(self.ws, rel)
        if notes:
            self._bump("deterministic_fixes", len(notes))
            res.notes += notes
            self.log(f"Engine autofix {rel}: " + "; ".join(notes))
            issues = self._mine(rel)
            if not issues:
                res.fixed = True
                return res
        strategies = ["coder"] * MAX_CODER_EDITS + ["reviewer"]
        last = set(issues)
        tried_reviewer = False
        for strat in strategies:
            if strat == "coder":
                if self.coder_edits.get(rel, 0) >= MAX_CODER_EDITS:
                    continue
                self.coder_edits[rel] = self.coder_edits.get(rel, 0) + 1
                changed = self._coder_edit(rel, issues)
            else:
                if tried_reviewer:
                    break
                tried_reviewer = True
                changed = self._reviewer_patch(rel, issues)
            now = self._mine(rel)
            if not now:
                res.fixed = True
                return res
            if not changed or set(now) == last:
                # no change, or the same checks still fail: never retry the same way -> next strategy
                self._bump("strategy_switches")
                if strat == "coder":
                    self.coder_edits[rel] = MAX_CODER_EDITS
                    self.log(f"No progress on {rel} ({'no change' if not changed else 'same failures'}): "
                             "switching to the Reviewer patch")
            issues, last = now, set(now)
        res.left = issues
        return res

    def fix_once(self, rel: str, issues: List[str]) -> bool:
        """One fix attempt for browser-verified issues (the caller re-runs the browser between rounds).
        Strategy: autofix -> Coder edit (max MAX_CODER_EDITS, skipped after a no-progress round) -> Reviewer patch."""
        if not hasattr(self, "prev"):
            self.prev, self.reviewed, self.refreshed = {}, set(), {}
        notes = autofix.fix_file(self.ws, rel)
        if notes:
            self._bump("deterministic_fixes", len(notes))
            self.log(f"Engine autofix {rel}: " + "; ".join(notes))
            self.prev[rel] = list(issues)
            return True
        if self.prev.get(rel) is not None and set(self.prev[rel]) != set(issues) \
                and self.refreshed.get(rel, 0) < MAX_LADDER_REFRESH:
            # different checks fail now, so the last fix DID something: start the ladder again instead of
            # staying exhausted for the rest of the step (bounded, or two checks could trade places forever)
            self.refreshed[rel] = self.refreshed.get(rel, 0) + 1
            self.coder_edits[rel] = 0
            self.reviewed.discard(rel)
            self.log(f"{rel}: the failing checks changed, so the fix ladder starts again "
                     f"({self.refreshed[rel]}/{MAX_LADDER_REFRESH})")
        if self.prev.get(rel) is not None and set(self.prev[rel]) == set(issues) \
                and self.coder_edits.get(rel, 0) < MAX_CODER_EDITS:
            self.coder_edits[rel] = MAX_CODER_EDITS             # same failures after a round: switch strategy
            self._bump("strategy_switches")
            self.log(f"No progress on {rel} after the last round: switching to the Reviewer patch")
        self.prev[rel] = list(issues)
        if self.coder_edits.get(rel, 0) < MAX_CODER_EDITS:
            self.coder_edits[rel] = self.coder_edits.get(rel, 0) + 1
            return self._coder_edit(rel, issues)
        if rel not in self.reviewed:
            self.reviewed.add(rel)
            return self._reviewer_patch(rel, issues)
        return False

    def run(self, fails: List[str]) -> Tuple[bool, List[str]]:
        """Fix every file named in `fails`, one file at a time. Returns (all fixed, remaining failures)."""
        groups = group_by_file(fails, self.files)
        for rel in groups:
            mine = self._mine(rel)
            if mine:
                self.log(f"Fixing {rel} ({len(mine)} issue(s))")
                self.fix_file(rel, mine)
        left = self.check()
        return (not left), left
