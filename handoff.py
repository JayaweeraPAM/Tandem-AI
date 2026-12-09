"""The Planner's handoff to the Coder: file structure, how the files link, and what the UI is for.

A local coder model guesses badly about things that span files: which stylesheet the page loads, which id the
script renders into, what the page is for and who uses it. The Planner (usually a stronger cloud model) decides
these once, in two keys of its plan reply:

  file_map   one row per file: its role, the files it loads (links_to), the ids / classes / functions other files
             rely on (provides) and what it needs from them (uses)
  ui_brief   the user's need, the audience, the primary action, the sections in order (id, class, purpose, what
             they hold) and the interactions (trigger -> result)

This module validates both (never raises), renders the slice each file needs into the Coder's prompt, writes them
into the Claude Code build spec, creates the directories before any file is written, and checks afterwards that
each file really provides and links what the map says.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

FILE_MAP_SPEC = """"file_map": [ {"path": "<every file the plan writes, e.g. index.html, css/style.css>",
  "role": "<one line: what this file is for>",
  "links_to": ["<files this one loads: <link href>, <script src>, import>"],
  "provides": ["<exact ids (#menu-grid), classes (.card) and functions (renderMenu) OTHER files rely on>"],
  "uses": ["<what it needs from the other files, e.g. '#menu-grid from index.html'>"]} ]
The file_map IS the project structure: one row per file in "steps[].files", nothing else. Name things once here and
use exactly these names in the step instructions, so the HTML, CSS and JS agree."""

UI_BRIEF_SPEC = """"ui_brief": {
  "user_need": "<what the user wants to get done with this UI, in one or two sentences>",
  "audience": "<who uses it, and on what device mostly>",
  "primary_action": "<the one thing the page must make easy, e.g. 'book a table'>",
  "layout": [ {"id": "<html id of a page section, top to bottom>", "class": "<css class>", "purpose": "<why it exists>",
                 "holds": "<what is in it, e.g. '6 menu cards: photo, name, price, tag'>",
                 "content_ref": "<content key it shows: items | blocks.<id> | tagline ...>"} ],
  "interactions": [ {"trigger": "<click .filter-btn>", "result": "<grid shows only that category; button gets .is-active>"} ],
  "states": ["<empty / loading / error / open-menu states the coder must handle>"]
}
The ui_brief is your explanation of the UI to the coder, who has not read the user's request as you have: it must
be enough to understand WHY each part exists and what a user does with it."""

PLANNER_BLOCK = ("\nFILE STRUCTURE + UI EXPLANATION: add two more keys to the JSON object.\n"
                 + FILE_MAP_SPEC + "\n" + UI_BRIEF_SPEC + "\n")

MAX_FILES = 40
MAX_LIST = 16
STATIC_NAMES = {"style.js": "style.css", "styles.css": "style.css", "main.js": "script.js", "app.js": "script.js"}


def _norm(p) -> str:
    p = str(p or "").strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p.lstrip("/")


def _strs(v, limit: int = MAX_LIST, size: int = 160) -> List[str]:
    if isinstance(v, str):
        v = [v]
    if not isinstance(v, list):
        return []
    out = []
    for x in v:
        if isinstance(x, (str, int, float)) and str(x).strip():
            s = str(x).strip()[:size]
            if s not in out:
                out.append(s)
    return out[:limit]


def plan_files(plan) -> List[str]:
    return list(dict.fromkeys(_norm(f) for s in (getattr(plan, "steps", None) or []) for f in (s.files or [])
                              if _norm(f)))


def fallback_file_map(plan) -> List[dict]:
    """A minimal map from the plan when the Planner gave none: each file with the title of the step that makes it."""
    rows = {}
    for s in getattr(plan, "steps", None) or []:
        for f in s.files or []:
            f = _norm(f)
            if f and f not in rows:
                rows[f] = {"path": f, "role": s.title, "links_to": [], "provides": [], "uses": []}
    return list(rows.values())


def validate_file_map(raw, plan=None, static: bool = False) -> Tuple[List[dict], List[str]]:
    """(rows, notes). Never raises. Every plan file gets a row; links to unknown files are dropped (noted)."""
    notes: List[str] = []
    rows: dict = {}
    for r in (raw if isinstance(raw, list) else []):
        if not isinstance(r, dict):
            continue
        path = _norm(r.get("path") or r.get("file"))
        if not path or path in rows or ".." in path.split("/"):
            continue
        rows[path] = {"path": path, "role": str(r.get("role") or "").strip()[:200],
                      "links_to": [_norm(x) for x in _strs(r.get("links_to"))],
                      "provides": _strs(r.get("provides")), "uses": _strs(r.get("uses"))}
        if len(rows) >= MAX_FILES:
            break
    if raw is not None and not rows:
        notes.append("the file_map was present but unusable")
    if static:
        for p in list(rows):
            name = p.rsplit("/", 1)[-1]
            if name in STATIC_NAMES:
                notes.append(f"file_map: {p} should be named {STATIC_NAMES[name]} on a static site")
    if plan is not None:
        fallback = {r["path"]: r for r in fallback_file_map(plan)}
        missing = [p for p in fallback if p not in rows]
        if rows and missing:
            notes.append("file_map had no row for " + ", ".join(missing) + "; added from the plan")
        for p in missing:
            rows[p] = fallback[p]
    known = set(rows)
    for r in rows.values():
        bad = [x for x in r["links_to"] if x not in known and not x.startswith(("http:", "https:", "//"))
               and _resolve(r["path"], x) not in known]
        if bad:
            notes.append(f"file_map: {r['path']} links to unknown file(s) {bad}; dropped")
            r["links_to"] = [x for x in r["links_to"] if x not in bad]
    return list(rows.values()), notes


def validate_ui_brief(raw) -> Tuple[Optional[dict], List[str]]:
    """(brief or None, notes). Never raises. Sizes trimmed, duplicate section ids dropped."""
    if not isinstance(raw, dict):
        return None, ([] if raw is None else ["the ui_brief was not an object"])
    notes: List[str] = []
    b = {k: str(raw.get(k) or "").strip()[:400] for k in ("user_need", "audience", "primary_action")}
    sections, seen = [], set()
    # "layout" in the Planner's reply ("sections" is the React Bits key); "sections" accepted too
    raw_secs = raw.get("layout") if isinstance(raw.get("layout"), list) else raw.get("sections")
    for s in (raw_secs if isinstance(raw_secs, list) else [])[:MAX_LIST]:
        if not isinstance(s, dict):
            continue
        sid = re.sub(r"[^\w-]+", "-", str(s.get("id") or "").strip().lstrip("#")).strip("-")[:40]
        if sid and sid in seen:
            notes.append(f"ui_brief: duplicate section id #{sid} dropped")
            continue
        if sid:
            seen.add(sid)
        sections.append({"id": sid, "class": str(s.get("class") or "").strip().lstrip(".")[:60],
                         "purpose": str(s.get("purpose") or "").strip()[:240],
                         "holds": str(s.get("holds") or "").strip()[:300],
                         "content_ref": str(s.get("content_ref") or "").strip()[:80]})
    inter = []
    for i in (raw.get("interactions") if isinstance(raw.get("interactions"), list) else [])[:MAX_LIST]:
        if isinstance(i, dict) and (i.get("trigger") or i.get("result")):
            inter.append({"trigger": str(i.get("trigger") or "").strip()[:160],
                          "result": str(i.get("result") or "").strip()[:240]})
        elif isinstance(i, str) and i.strip():
            inter.append({"trigger": i.strip()[:160], "result": ""})
    b["sections"], b["interactions"], b["states"] = sections, inter, _strs(raw.get("states"), 8, 200)
    if not (b["user_need"] or sections):
        return None, notes + ["the ui_brief had no user_need and no sections"]
    return b, notes


# ── rendering ──────────────────────────────────────────────────────────────────────────────────────────
def _resolve(src: str, link: str) -> str:
    """'css/style.css' linked from 'pages/a.html' as '../css/style.css' -> 'css/style.css'."""
    base = src.rsplit("/", 1)[0].split("/") if "/" in src else []
    parts = base + _norm(link).split("/")
    out: List[str] = []
    for p in parts:
        if p == "..":
            if out:
                out.pop()
        elif p and p != ".":
            out.append(p)
    return "/".join(out)


def _rel_link(src: str, target: str) -> str:
    """How `src` must write the path of `target` (relative to its own folder)."""
    a = src.split("/")[:-1]
    b = target.split("/")
    i = 0
    while i < len(a) and i < len(b) - 1 and a[i] == b[i]:
        i += 1
    return "/".join([".."] * (len(a) - i) + b[i:])


def tree_text(rows: Iterable[dict]) -> str:
    """An indented tree: folders once, each file with its role."""
    lines, seen = [], set()
    for r in sorted(rows, key=lambda r: ("/" in r["path"], r["path"])):
        parts = r["path"].split("/")
        for d in range(len(parts) - 1):
            folder = "/".join(parts[:d + 1])
            if folder not in seen:
                seen.add(folder)
                lines.append("  " * d + parts[d] + "/")
        lines.append("  " * (len(parts) - 1) + parts[-1] + (f"  - {r['role']}" if r.get("role") else ""))
    return "\n".join(lines)


def _row_text(r: dict, full: bool = True) -> str:
    out = [f"{r['path']}: {r.get('role') or ''}".rstrip(": ")]
    if r.get("links_to"):
        out.append("  links to: " + ", ".join(f"{t} (write it as \"{_rel_link(r['path'], t)}\")"
                                              if full and _rel_link(r['path'], t) != t else t
                                              for t in r["links_to"]))
    if r.get("provides"):
        out.append("  provides: " + ", ".join(r["provides"]))
    if r.get("uses"):
        out.append("  uses: " + ", ".join(r["uses"]))
    return "\n".join(out)


def ui_text(ui_brief: dict, ext: str = "") -> str:
    """The UI explanation for one kind of file: HTML gets all of it, JS the interactions and ids, CSS the classes."""
    if not ui_brief:
        return ""
    ext = ext.lower().lstrip(".")
    lines = []
    if ext in ("", "html", "htm", "md"):
        for k, label in (("user_need", "What the user needs"), ("audience", "Who uses it"),
                         ("primary_action", "Primary action (make it obvious)")):
            if ui_brief.get(k):
                lines.append(f"{label}: {ui_brief[k]}")
    secs = ui_brief.get("sections") or []
    if secs:
        lines.append("Sections, top to bottom:")
        for s in secs:
            sel = (f"#{s['id']}" if s.get("id") else "") + (f" .{s['class']}" if s.get("class") else "")
            if ext == "css":
                lines.append(f"  - {sel.strip()}: {s.get('holds') or s.get('purpose')}")
            elif ext in ("js", "mjs", "jsx", "ts", "tsx"):
                if s.get("content_ref") or s.get("id"):
                    lines.append(f"  - {sel.strip()}: {s.get('holds') or s.get('purpose')}"
                                 + (f" (data: {s['content_ref']})" if s.get("content_ref") else ""))
            else:
                lines.append(f"  - {sel.strip()} - {s.get('purpose')}" + (f"; holds {s['holds']}" if s.get("holds") else "")
                             + (f" (content: {s['content_ref']})" if s.get("content_ref") else ""))
    if ext != "css" and ui_brief.get("interactions"):
        lines.append("Interactions:")
        lines += [f"  - {i['trigger']} -> {i['result']}".rstrip(" ->") for i in ui_brief["interactions"]]
    if ext != "css" and ui_brief.get("states"):
        lines.append("States to handle: " + "; ".join(ui_brief["states"]))
    return "\n".join(lines)


def coder_block(rel: str, file_map: List[dict], ui_brief: Optional[dict]) -> str:
    """What the Coder must know about the rest of the project while writing `rel`."""
    rel = _norm(rel)
    parts = []
    if file_map:
        mine = next((r for r in file_map if r["path"] == rel), None)
        others = [r for r in file_map if r["path"] != rel]
        block = ["PROJECT STRUCTURE (decided by the Planner; every file below exists or will exist):",
                 tree_text(file_map)]
        if mine:
            block.append("THIS FILE - " + _row_text(mine))
            if mine.get("links_to"):
                block.append("It MUST load exactly those files with exactly those relative paths.")
            if mine.get("provides"):
                block.append("It MUST define exactly those ids / classes / functions with these names: other files "
                             "depend on them.")
        rel_others = [r for r in others if r.get("provides") or r.get("links_to")]
        if rel_others:
            block.append("HOW THE OTHER FILES CONNECT (use their names as written):")
            block += [_row_text(r, full=False) for r in rel_others]
        parts.append("\n".join(block))
    ut = ui_text(ui_brief or {}, rel.rsplit(".", 1)[-1] if "." in rel else "")
    if ut:
        parts.append("THE UI, EXPLAINED BY THE PLANNER:\n" + ut)
    return "\n\n".join(parts)


def spec_markdown(file_map: List[dict], ui_brief: Optional[dict]) -> str:
    """The two sections of the Claude Code build spec."""
    md = []
    if ui_brief:
        md.append("## What the user needs (UI brief)\n" + ui_text(ui_brief) + "\n")
    if file_map:
        md.append("## File structure and links\n```\n" + tree_text(file_map) + "\n```\n"
                  + "\n".join("- " + _row_text(r).replace("\n", "\n  ") for r in file_map) + "\n\n"
                  "Use exactly these paths, ids, classes and function names: the files depend on each other.\n")
    return "\n".join(md)


def scaffold_dirs(ws, file_map: List[dict]) -> List[str]:
    """Create the folders of the structure (never files: an empty file counts as a failed write)."""
    made = []
    root = Path(ws).resolve()
    for r in file_map or []:
        if "/" not in r["path"]:
            continue
        d = (root / r["path"]).parent.resolve()
        if root not in d.parents and d != root:
            continue
        if not d.exists():
            try:
                d.mkdir(parents=True, exist_ok=True)
                made.append(d.relative_to(root).as_posix())
            except OSError:
                pass
    return made


# ── after writing ──────────────────────────────────────────────────────────────────────────────────────
_FUNC = re.compile(r"^([A-Za-z_$][\w$]*)\s*(?:\(\s*[^)]*\))?$")


def _provided(text: str, ext: str, thing: str) -> Optional[bool]:
    """True/False when `thing` can be checked in this kind of file, None when it cannot."""
    t = thing.strip().split()[0] if thing.strip() else ""
    if not t:
        return None
    if t.startswith("#"):
        name = re.escape(t[1:])
        if ext in ("html", "htm", "jsx", "tsx"):
            return bool(re.search(r"""\bid\s*=\s*["'{]?\s*%s\b""" % name, text))
        if ext == "css":
            return bool(re.search(r"#%s(?![\w-])" % name, text))
        return None
    if t.startswith("."):
        name = re.escape(t[1:])
        if ext in ("html", "htm"):
            return bool(re.search(r"""\bclass\s*=\s*["'][^"']*(?<![\w-])%s(?![\w-])""" % name, text))
        if ext == "css":
            return bool(re.search(r"\.%s(?![\w-])" % name, text))
        if ext in ("js", "mjs", "jsx", "ts", "tsx"):
            return t[1:] in text
        return None
    m = _FUNC.match(t)
    if m and ext in ("js", "mjs", "jsx", "ts", "tsx"):
        return bool(re.search(r"\b%s\b" % re.escape(m.group(1)), text))
    return None


def contract_problems(ws, rel: str, file_map: List[dict]) -> List[str]:
    """What `rel` was supposed to provide / load according to the file map but does not."""
    rel = _norm(rel)
    row = next((r for r in file_map or [] if r["path"] == rel), None)
    p = Path(ws) / rel
    if not row or not p.is_file():
        return []
    text = p.read_text(encoding="utf-8", errors="replace")
    ext = p.suffix.lower().lstrip(".")
    out = []
    # markup a script renders (cards built from the data) counts too: look in the scripts this file loads
    scripts = ""
    for t in row.get("links_to") or []:
        sp = Path(ws) / _resolve(rel, t)
        if sp.suffix.lower() in (".js", ".mjs", ".jsx", ".ts", ".tsx") and sp.is_file():
            scripts += sp.read_text(encoding="utf-8", errors="replace")
    missing = [x for x in row.get("provides") or [] if _provided(text, ext, x) is False
               and not (scripts and x.strip()[:1] in "#." and _provided(scripts, "js", "." + x.strip()[1:].split()[0]))]
    if missing:
        out.append(f"{rel}: the file map says it provides {', '.join(missing)} (other files rely on them) but "
                   "they are not defined here; use exactly these names")
    if ext in ("html", "htm", "js", "mjs", "jsx", "ts", "tsx", "css"):
        absent = []
        for t in row.get("links_to") or []:
            if t.startswith(("http:", "https:", "//")):
                continue
            want = _rel_link(rel, t)
            stem = re.escape(want.rsplit(".", 1)[0] if ext in ("js", "mjs", "jsx", "ts", "tsx") else want)
            if not re.search(r"""["'(/]\.?/?%s""" % stem, text):
                absent.append(want)
        if absent:
            out.append(f"{rel}: must load {', '.join(absent)} (exact relative paths from the file map)")
    return out
