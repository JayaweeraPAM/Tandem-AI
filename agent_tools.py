"""Agent tools beyond read/write: exact edits, file search, project instructions and command permissions.

Written for Tandem AI from the behaviours in replica/recon.md (public documentation of agentic coding tools):
- edit_file: replace ONE exact, unique piece of text. A missing or ambiguous match is refused with the reason
  (and the candidate line numbers), so the model widens its context instead of rewriting the whole file.
- glob / grep: find files by pattern and lines by regex, inside the workspace only.
- TANDEM.md / AGENTS.md: the user's standing instructions for a project, added to every prompt.
- Command permissions: deny > allow > ask. Safe build/test/inspect commands run without asking; anything else asks
  (Allow once / Always allow / Deny), and "Always allow" is saved for that project.
Everything is confined to the workspace folder."""
from __future__ import annotations

import fnmatch
import json
import os
import re
from pathlib import Path
from typing import List, Optional, Tuple

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next", ".idea", ".tandem"}
MAX_GLOB = 200
MAX_GREP_LINES = 120
MAX_FILE_BYTES = 1_000_000
INSTRUCTION_FILES = ("TANDEM.md", "AGENTS.md")
MAX_INSTRUCTIONS = 6000


# ── paths ────────────────────────────────────────────────────────────────────────────────────────────────────────
def _inside(ws: str, path: str) -> Optional[Path]:
    root = Path(ws).resolve()
    p = (root / path).resolve() if not os.path.isabs(path) else Path(path).resolve()
    return p if (p == root or root in p.parents) else None


def _rel(ws: str, p: Path) -> str:
    return os.path.relpath(p, ws).replace(os.sep, "/")


def _walk(ws: str):
    for d, dirs, files in os.walk(ws):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS and not x.startswith(".tandem"))
        for f in sorted(files):
            yield Path(d) / f


# ── edit_file ────────────────────────────────────────────────────────────────────────────────────────────────────
def plan_edit(text: str, old: str, new: str, replace_all: bool = False) -> Tuple[Optional[str], str]:
    """(new_text, note) or (None, reason). Exact match first; if absent, one whitespace-insensitive line match
    (small models drop or change indentation) - never a fuzzy guess beyond that."""
    if old == "":
        return None, "old_string is empty: to create or replace a whole file use write_file"
    if old == new:
        return None, "old_string and new_string are identical: nothing to change"
    n = text.count(old)
    if n == 1 or (n > 1 and replace_all):
        return text.replace(old, new) if replace_all else text.replace(old, new, 1), \
            f"replaced {n} occurrence(s)" if replace_all else "replaced 1 occurrence"
    if n > 1:
        lines = [text[:m.start()].count("\n") + 1 for m in re.finditer(re.escape(old), text)][:8]
        return None, (f"old_string appears {n} times (lines {', '.join(map(str, lines))}): include more surrounding "
                      "lines so it matches exactly once, or set replace_all to true")
    want = [ln.strip() for ln in old.strip("\n").split("\n")]
    lines = text.split("\n")
    hits = [i for i in range(len(lines) - len(want) + 1) if [ln.strip() for ln in lines[i:i + len(want)]] == want]
    if len(hits) == 1:
        i = hits[0]
        indent = re.match(r"\s*", lines[i]).group(0)
        repl = [indent + ln.lstrip() if ln.strip() else ln for ln in new.strip("\n").split("\n")] \
            if not new.startswith((" ", "\t")) else new.strip("\n").split("\n")
        lines[i:i + len(want)] = repl
        return "\n".join(lines), f"replaced 1 occurrence at line {i + 1} (matched ignoring indentation)"
    first = want[0] if want else ""
    near = [k + 1 for k, ln in enumerate(lines) if first and first[:30] in ln][:5]
    return None, ("old_string was not found in the file (it must match the current text exactly, including "
                  "punctuation)" + (f"; its first line looks like lines {', '.join(map(str, near))}: read_file and "
                                    "copy the exact text" if near else "; read_file first and copy the exact text"))


def edit_file(ws: str, data: dict) -> Tuple[Optional[str], Optional[str], str]:
    """(abs_path, new_text, message). new_text None = refused (message says why)."""
    path = str(data.get("path") or data.get("file") or "")
    old = data.get("old_string", data.get("old", data.get("search")))
    new = data.get("new_string", data.get("new", data.get("replace")))
    if not path or old is None or new is None:
        return None, None, ('edit_file needs {"tool":"edit_file","path":"...","old_string":"exact current text",'
                            '"new_string":"replacement"}')
    p = _inside(ws, path)
    if p is None:
        return None, None, f"Refused: {path} is outside the workspace"
    if not p.is_file():
        return None, None, f"{_rel(ws, p) if p else path} does not exist: create it with write_file"
    text = p.read_text(encoding="utf-8", errors="replace")
    new_text, note = plan_edit(text, str(old), str(new), bool(data.get("replace_all")))
    if new_text is None:
        return str(p), None, f"edit_file refused for {_rel(ws, p)}: {note}"
    return str(p), new_text, f"{_rel(ws, p)}: {note}"


# ── glob / grep ──────────────────────────────────────────────────────────────────────────────────────────────────
def glob(ws: str, pattern: str) -> str:
    pattern = (pattern or "*").replace("\\", "/").lstrip("./")
    if "/" not in pattern and not pattern.startswith("**"):
        pattern = "**/" + pattern
    out = []
    for p in _walk(ws):
        rel = _rel(ws, p)
        if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(rel, pattern.replace("**/", "", 1)):
            out.append(rel)
            if len(out) >= MAX_GLOB:
                break
    if not out:
        return f"No files match {pattern}"
    return f"{len(out)} file(s) match {pattern}" + (" (first 200)" if len(out) >= MAX_GLOB else "") + ":\n" + \
        "\n".join(out)


def grep(ws: str, pattern: str, glob_pat: str = "", mode: str = "content", ignore_case: bool = False) -> str:
    try:
        rx = re.compile(pattern, re.I if ignore_case else 0)
    except re.error as e:
        return f"Invalid regex {pattern!r}: {e}. Escape special characters like ( ) {{ }} [ ] . * + ?"
    gp = (glob_pat or "").replace("\\", "/")
    lines, files, counts = [], [], {}
    for p in _walk(ws):
        rel = _rel(ws, p)
        if gp and not (fnmatch.fnmatch(rel, gp) or fnmatch.fnmatch(p.name, gp)):
            continue
        try:
            if p.stat().st_size > MAX_FILE_BYTES:
                continue
            raw = p.read_bytes()
        except OSError:
            continue
        if b"\0" in raw[:2048]:
            continue
        text = raw.decode("utf-8", errors="replace")
        hit = 0
        for i, ln in enumerate(text.split("\n"), 1):
            if rx.search(ln):
                hit += 1
                if mode == "content" and len(lines) < MAX_GREP_LINES:
                    lines.append(f"{rel}:{i}: {ln.strip()[:200]}")
        if hit:
            files.append(rel)
            counts[rel] = hit
    if not files:
        return f"No matches for {pattern!r}" + (f" in {gp}" if gp else "")
    if mode == "files":
        return f"{len(files)} file(s) contain {pattern!r}:\n" + "\n".join(files)
    if mode == "count":
        return "\n".join(f"{f}: {n}" for f, n in counts.items()) + f"\ntotal: {sum(counts.values())}"
    total = sum(counts.values())
    return f"{total} match(es) in {len(files)} file(s)" + (f" (first {MAX_GREP_LINES} shown)" if total > len(lines)
                                                          else "") + ":\n" + "\n".join(lines)


# ── TANDEM.md / AGENTS.md ────────────────────────────────────────────────────────────────────────────────────────
def user_instructions_path() -> Path:
    import paths
    return Path(paths.SETTINGS_DIR) / "TANDEM.md"


def project_instructions(ws: Optional[str]) -> str:
    """The user's standing instructions: their personal TANDEM.md, then the project's TANDEM.md / AGENTS.md.
    Returned as a prompt block ('' when there are none)."""
    parts = []
    srcs = [user_instructions_path()]
    if ws:
        srcs += [Path(ws) / n for n in INSTRUCTION_FILES]
    for p in srcs:
        try:
            if p.is_file():
                t = p.read_text(encoding="utf-8", errors="replace").strip()
                if t:
                    label = "your personal TANDEM.md" if p == srcs[0] else f"project {p.name}"
                    parts.append(f"[{label}]\n{t}")
        except OSError:
            continue
    if not parts:
        return ""
    body = "\n\n".join(parts)
    if len(body) > MAX_INSTRUCTIONS:
        body = body[:MAX_INSTRUCTIONS] + "\n... [instructions truncated]"
    return ("USER INSTRUCTIONS (standing rules for this project, written by the user; follow them unless the goal "
            "says otherwise):\n" + body + "\n\n")


# ── command permissions ──────────────────────────────────────────────────────────────────────────────────────────
# Run without asking: building, testing, installing declared dependencies, and read-only inspection.
SAFE_RULES = ["npm install *", "npm install", "npm ci", "npm i", "npm run build", "npm run build *", "npm test",
              "npm run test *", "npm run lint", "npx vite build *", "npx vite build", "node --check *", "node -v",
              "python -m pytest *", "python -m pytest", "pytest *", "pytest", "python -m py_compile *",
              "git status", "git diff *", "git diff", "git log *", "ls *", "ls", "dir", "dir *", "cat *", "type *",
              "pwd", "echo *"]
# a safe prefix must not carry a second command: 'git diff && rm -rf x' is not 'git diff'
COMPOUND = re.compile(r"&&|\|\||[;|<>`]|\$\(|\n")
# Never run, even when the user is away: destructive or system-level.
DENY_RULES = ["rm -rf /*", "rm -rf ~*", "format *", "del /s *", "rd /s *", "rmdir /s *", "shutdown *", "reg *",
              "diskpart*", "mkfs*", "dd if=*", "* | sh", "* | bash", "curl * | *", "iwr * | iex*", "powershell -enc*",
              "git push *", "git push", "npm publish*", "Remove-Item -Recurse * C:\\*"]


def rule_matches(rule: str, cmd: str) -> bool:
    """'npm run test *' = that prefix plus anything; otherwise an exact match (case-insensitive, spaces collapsed).
    '*' elsewhere is a wildcard."""
    norm = lambda s: re.sub(r"\s+", " ", s.strip()).lower()  # noqa: E731
    r, c = norm(rule), norm(cmd)
    if r.endswith(" *") and "*" not in r[:-2]:
        return c == r[:-2] or c.startswith(r[:-2] + " ")
    return fnmatch.fnmatchcase(c, r) if "*" in r else c == r


def _project_rules_path(ws: str) -> Path:
    return Path(ws) / ".tandem" / "permissions.json"


def load_rules(ws: str) -> dict:
    import settings
    user = (settings.get().data.get("permissions") or {}) if hasattr(settings.get(), "data") else {}
    proj = {}
    try:
        proj = json.loads(_project_rules_path(ws).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return {"allow": list(user.get("allow") or []) + list(proj.get("allow") or []),
            "deny": list(user.get("deny") or []) + list(proj.get("deny") or []),
            "mode": (user.get("mode") or "ask")}


def save_project_allow(ws: str, rule: str) -> None:
    p = _project_rules_path(ws)
    try:
        cur = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, ValueError):
        cur = {}
    allow = list(dict.fromkeys(list(cur.get("allow") or []) + [rule]))
    cur["allow"] = allow
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cur, indent=2), encoding="utf-8")


def decide(ws: str, cmd: str) -> Tuple[str, str]:
    """('allow' | 'deny' | 'ask', why). deny > allow > ask; mode 'allow_all' turns ask into allow, 'deny_unlisted'
    turns it into deny (for unattended runs)."""
    rules = load_rules(ws)
    for r in DENY_RULES + rules["deny"]:
        if rule_matches(r, cmd):
            return "deny", f"matches the deny rule '{r}'"
    compound = bool(COMPOUND.search(cmd))
    for r in ([] if compound else SAFE_RULES + rules["allow"]):
        if rule_matches(r, cmd):
            return "allow", f"matches '{r}'"
    if rules["mode"] == "allow_all" and not compound:
        return "allow", "commands are set to run without asking"
    if rules["mode"] == "deny_unlisted":
        return "deny", "only listed commands may run (Settings)"
    return "ask", "not on the allow list"


def suggest_rule(cmd: str) -> str:
    """'Always allow' saves the command's first two words as a prefix rule ('npm run dev' -> 'npm run *')."""
    words = cmd.strip().split()
    return " ".join(words[:2]) + " *" if len(words) > 2 else cmd.strip()
