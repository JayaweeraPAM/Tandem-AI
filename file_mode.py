"""File-by-file generation: for a step that lists files still to write, the ENGINE drives it.

The model gets a short single-turn prompt (rules + the step + engine-built context) and replies with ONLY
the complete contents of one file in a code block. The engine salvages the code, validates and saves it,
and runs the acceptance checks in code. There is no tool protocol and no chat history to poison.

Retry ladder (protocol / format problems NEVER reach the cloud Planner):
    salvage the reply -> fresh single-turn retry (temperature +0.1, up to 0.4) -> Brain (cloud) writes the file
    -> ask the user. Only an acceptance-check failure after a VALID write goes back to the Planner."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import List, Optional, Tuple

import reply_parse
import step_check
import write_guard

TEXT_EXT = {".html", ".htm", ".css", ".js", ".mjs", ".json", ".md", ".txt", ".svg", ".py", ".ts", ".tsx", ".jsx", ".xml",
            ".yml", ".yaml", ".toml", ".sh"}
MAX_TRIES = 4
MAX_FIX_ROUNDS = 2
FIX_FULL_LIMIT = 14000        # up to this size a fix round rewrites the whole file; above it, rules are appended
TEMP_BASE, TEMP_STEP, TEMP_MAX = 0.15, 0.1, 0.4
FENCE_RX = re.compile(r"```[ \t]*([A-Za-z0-9_+#.-]*)[ \t]*\r?\n(.*?)```", re.S)
LANG_LABELS = {"css", "html", "js", "javascript", "json", "text", "txt", "markdown", "md", "python", "ts", "typescript"}

SYSTEM_RULES = ("You write exactly ONE file per reply. Reply with ONLY the complete contents of that file in a single "
                "code block. No explanation before or after, no JSON, no tool calls. Follow the requirements exactly, "
                "write every part completely (no TODOs, no 'add more here'), keep it under ~150 lines.")


def reply_line(rel: str, append: bool = False) -> str:
    """The ONE source of truth for the reply format: used by the main prompt and by every correction."""
    if append:
        return f"Reply with ONLY the new code to add to the end of `{rel}` in one code block."
    return f"Reply with ONLY the complete contents of `{rel}` in one code block."


def correction_line(rel: str, kind: str, detail: str = "", append: bool = False) -> str:
    """One short correction, built from the same template as the main prompt (never mentions another format)."""
    why = {"degenerate": "Your last reply looped or contained a base64 blob. Never use base64 or data: URIs; "
                         "for images use a CSS gradient or a short inline <svg>.",
           "empty": "Your last reply was empty.", "unparseable": "Your last reply had no usable code (no explanations or reasoning: only the code block).",
           "truncated": "Your last reply was cut off; keep the file shorter.",
           "refused": f"Your last reply was not accepted: {detail[:160]}",
           "check": "Fix exactly these problems:\n" + detail[:2000] + "\n"}.get(kind, "Your last reply was not usable.")
    return f"{why} {reply_line(rel, append)}"


# ── salvage ───────────────────────────────────────────────────────────────────────────────
def continue_line(rel: str) -> str:
    return (f"Continue `{rel}` from exactly where you stopped. Reply with ONLY the remaining code, "
            "starting with the next line, in one code block.")


def partial_code(response: str) -> str:
    """The code inside a reply whose code block was cut off (no closing fence)."""
    t = (response or "").strip()
    if "</think>" in t:
        t = t.split("</think>")[-1].strip()
    fi = t.find("```")
    if fi > 0 and not reply_parse.HEAD_RE.search(t):     # reasoning / chatter before the code block: drop it
        t = t[fi:]
    hm = reply_parse.HEAD_RE.search(t)
    if hm:                                               # a <<<TOOL ...>>> block that was cut off: keep just its body
        t = t[hm.end():].lstrip("\n").replace(reply_parse.END, "")
    m = re.match(r"^```[ \t]*([A-Za-z0-9_+#.-]*)[ \t]*\r?\n", t)
    if m:
        t = t[m.end():]
    t = t.rsplit("```", 1)[0] if t.count("```") % 2 == 1 and t.rstrip().endswith("```") else t
    return strip_lang_label(t).rstrip()


def join_continuation(first: str, more: str) -> str:
    """Append a continuation to a cut-off file, dropping a repeated overlapping line."""
    more = partial_code(more)
    a_lines = first.rstrip().split("\n")
    b_lines = more.split("\n")
    if a_lines and b_lines and a_lines[-1].strip() and a_lines[-1].strip() == b_lines[0].strip():
        b_lines = b_lines[1:]
    return "\n".join(a_lines + b_lines).rstrip() + "\n"


def strip_lang_label(text: str) -> str:
    lines = text.split("\n")
    if lines and lines[0].strip().lower() in LANG_LABELS and len(lines) > 1:
        return "\n".join(lines[1:])
    return text


def looks_like_code(ext: str, text: str) -> bool:
    t = text.strip()
    if len(t) < 40:
        return False
    if ext in (".css",):
        return "{" in t and "}" in t and ":" in t
    if ext in (".html", ".htm", ".svg", ".xml"):
        return "<" in t and ">" in t
    if ext in (".js", ".mjs", ".ts", ".tsx", ".jsx"):
        return bool(re.search(r"[;{}]|=>|\bfunction\b|\bconst\b|\blet\b", t))
    if ext == ".json":
        return t[0] in "{["
    return "\n" in t


def is_degenerate(response: str) -> bool:
    s = (response or "").strip()
    if len(s) < 40:
        return True
    if re.match(r"^\w+ [^\n]*: \d+ chars$", s) or re.match(r"^\(.{0,120}\)$", s) or "usable tool call" in s[:120]:
        return True
    m = re.search(r"\{[^{}]*\"tool\"[^{}]*\}", s, re.S)
    if m and len(s) < 200:
        try:
            d = json.loads(m.group(0))
            if isinstance(d, dict) and len(str(d.get("content") or "")) < 20:
                return True
        except ValueError:
            pass
    return False


REASONING_RX = re.compile(r"^\s*(okay|ok,|let me|first,|i need to|i'll|so,|alright|hmm|wait)\b", re.IGNORECASE)


def is_reasoning_only(response: str) -> bool:
    """Prose that thinks aloud with no code block at all (a thinking model that ran out of budget)."""
    t = (response or "").strip()
    return bool(t) and "```" not in t and "<<<TOOL" not in t and bool(REASONING_RX.match(t))


def lenient_json_write(text: str, rel: str) -> Tuple[str, str]:
    """A write_file JSON reply with unescaped inner quotes: take everything between "content":" and the final "},
    unescape best effort, and accept it only if the code passes the syntax checks."""
    t = (text or "").strip()
    t = re.sub(r"^```[A-Za-z]*\s*|```\s*$", "", t).strip()
    cm = re.search(r'"content"\s*:\s*"', t)
    if not cm or not re.search(r'"tool"\s*:\s*"write_file"', t):
        return "", ""
    body = t[cm.end():]
    end = body.rfind('"}')
    if end < 0:
        end = body.rfind('"')
        if end < 0 or body[end + 1:].strip():
            return "", ""
    body = body[:end]
    mapping = {"n": "\n", "t": "\t", "r": "", '"': '"', "\\": "\\", "/": "/"}
    body = re.sub(r'\\(["\\/ntr])', lambda m: mapping[m.group(1)], body)
    if len(body.strip()) < write_guard.MIN_CHARS or write_guard.truncation_problem(rel, body):
        return "", ""
    return body.rstrip("\n") + "\n", "json-lenient"


EDIT_REPLY_RX = re.compile(r"^\s*(?:<<<\s*(?:EDIT|SEARCH|EMPTY|APPEND)(?![A-Za-z])|<{5,7}\s*SEARCH)", re.M)


def salvage(response: str, rel: str) -> Tuple[str, str]:
    """(content, how). how in block | json | fence | inline | raw | truncated | edit | ''. Content '' = nothing
    usable. 'edit' = the reply is SEARCH/REPLACE edit blocks, not a file: the caller applies them to the current
    file (it must never be written as the file's content)."""
    t = (response or "").strip()
    if "</think>" in t:
        t = t.split("</think>")[-1].strip()
    if EDIT_REPLY_RX.search(t):                                  # (<<<END>>> alone is the file block format)
        return "", "edit"
    ext = Path(rel).suffix.lower()
    pr = reply_parse.parse_reply(t)
    if pr.kind == "delimited" and pr.truncated:
        return "", "truncated"
    if pr.kind == "json" and pr.truncated:                      # unescaped quotes etc.: valid code is never discarded
        body, how = lenient_json_write(t, rel)
        if body:
            return body, how
        return "", "truncated"
    if pr.tool_json and pr.tool == "write_file":
        d = json.loads(pr.tool_json)
        body = str(d.get("content") or "")
        if len(body.strip()) >= write_guard.MIN_CHARS:
            return body, "block" if pr.kind == "delimited" else "json"
        return "", ""
    blocks = [m.group(2) for m in FENCE_RX.finditer(t)]
    if blocks:
        body = max(blocks, key=len)
        return strip_lang_label(body).strip("\n") + "\n", "fence"
    if t.count("```") % 2 == 1:                                  # an opened fence that never closed
        return "", "truncated"
    m = re.match(r"^\s*write_file\s+\S+?:\s*(.+)$", t, re.S)
    if m and len(m.group(1).strip()) >= 40:
        return m.group(1).strip() + "\n", "inline"
    raw = strip_lang_label(t)
    if raw.lstrip().startswith('{"tool"') or raw.lstrip().startswith("{ \"tool\""):
        return "", ""                                              # a tool call without usable content, not code
    if looks_like_code(ext, raw) and not re.match(r"^(here|sure|certainly|below|this)\b", raw, re.I):
        return raw.strip("\n") + "\n", "raw"
    return "", ""


# ── engine-built context ───────────────────────────────────────────────────────────────────
def _outline(html: str, limit: int = 40) -> List[str]:
    from html.parser import HTMLParser
    out: List[str] = []
    depth = {"n": 0}
    SEC = {"header", "nav", "main", "section", "article", "footer", "aside", "form", "ul", "button", "h1", "h2", "h3"}

    class P(HTMLParser):
        def handle_starttag(self, tag, attrs):
            if tag in SEC and len(out) < limit:
                a = dict(attrs)
                bits = tag + ("#" + a["id"] if a.get("id") else "") + ("." + ".".join(a["class"].split()) if a.get("class") else "")
                out.append("  " * min(depth["n"], 4) + bits)
            if tag not in ("meta", "link", "img", "br", "hr", "input", "source"):
                depth["n"] += 1

        def handle_endtag(self, tag):
            depth["n"] = max(0, depth["n"] - 1)
    try:
        P().feed(html)
    except Exception:
        pass
    return out


def build_context(ws, rel: str, step=None, current: Optional[str] = None, tail: bool = False) -> str:
    """Facts extracted in code so the model never has to read or remember other files."""
    ws = Path(ws)
    ext = Path(rel).suffix.lower()
    parts: List[str] = []
    idx = ws / "index.html"
    if ext in (".css", ".js", ".mjs") and idx.is_file():
        html = idx.read_text(encoding="utf-8", errors="replace")
        d = step_check._Doc()
        d.feed(html)
        if ext == ".css":
            parts.append(f"CLASSES used in index.html (define EVERY one of them): {', '.join(sorted(d.classes)) or '(none)'}")
            if d.ids:
                parts.append("IDS used in index.html: " + ", ".join(sorted(d.ids)))
            parts.append("PAGE STRUCTURE:\n" + "\n".join(_outline(html)))
        else:
            data_attrs = sorted(set(re.findall(r'\b(data-[\w-]+)=', html)))
            btns = sorted(set(re.findall(r'<button[^>]*\bid="([\w-]+)"', html)))
            nav_ids = sorted(set(re.findall(r'<(?:nav|ul)[^>]*\bid="([\w-]+)"', html)))
            parts.append("ELEMENT IDS you must target (use exactly these): " + (", ".join(sorted(d.ids)) or "(none)"))
            parts.append("CLASSES available: " + (", ".join(sorted(d.classes)) or "(none)"))
            if btns:
                parts.append("BUTTON ids: " + ", ".join(btns))
            if nav_ids:
                parts.append("NAV/menu container ids: " + ", ".join(nav_ids))
            if data_attrs:
                parts.append("DATA attributes: " + ", ".join(data_attrs))
            anchors = sorted(set(re.findall(r'href="#([\w-]+)"', html)))
            if anchors:
                parts.append("SMOOTH-SCROLL anchor targets: " + ", ".join("#" + a for a in anchors))
    elif ext in (".html", ".htm"):
        others = sorted(p.name for p in ws.iterdir() if p.is_file() and p.suffix in (".css", ".js") and p.name != rel) \
            if ws.is_dir() else []
        planned = [f for f in (getattr(step, "files", None) or []) if f != rel]
        links = sorted(set(others + [f for f in planned if f.endswith((".css", ".js"))]))
        if links:
            parts.append("Link these files from index.html (they are written in later steps): " + ", ".join(links))
    have = []
    if ws.is_dir():
        for p in sorted(ws.iterdir()):
            if p.is_file() and not p.name.startswith("."):
                have.append(f"{p.name}: {p.stat().st_size} bytes")
    if have:
        parts.append("FILES SO FAR: " + "; ".join(have))
    if current:
        if tail:       # append mode: the end of the file is what matters (never a silently cut-off copy)
            parts.append(f"END OF CURRENT {rel} (your new code is appended after this; do not repeat existing rules):\n{current[-3000:]}")
        else:
            parts.append(f"CURRENT {rel} (complete file):\n{current[:FIX_FULL_LIMIT]}")
    return "\n".join(parts)


def _css_rules(css: str) -> List[str]:
    """Top-level rule blocks of a stylesheet (at-rules kept whole), normalised for comparison."""
    text = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    out, depth, start = [], 0, 0
    for i, ch in enumerate(text):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                out.append(text[start:i + 1].strip())
                start = i + 1
    return out


def merge_css(current: str, new: str) -> str:
    """Append only the rules of `new` that are not already in `current` (a reply that held just the new rules is
    valid work, not something to discard)."""
    norm = lambda r: re.sub(r"\s+", " ", r).strip()          # noqa: E731
    have = {norm(r) for r in _css_rules(current)}
    fresh = [r for r in _css_rules(new) if norm(r) not in have]
    if not fresh:
        return current
    return current.rstrip() + "\n\n" + "\n\n".join(fresh) + "\n"


def is_append_step(ws, step, rel: str) -> bool:
    p = Path(ws) / rel
    if not (p.is_file() and p.stat().st_size >= write_guard.MIN_CHARS):
        return False
    text = f"{step.title} {step.instruction}".lower()
    return bool(re.search(r"\b(append|add|extend|additional|more)\b", text)) and not re.search(
        r"\b(create|write (a )?complete|rewrite|from scratch)\b", text)


def is_file_step(step) -> bool:
    """Every file this step names is a text file the engine can write in file mode."""
    files = [f.strip() for f in (step.files or []) if f and f.strip()]
    return bool(files) and all(Path(f).suffix.lower() in TEXT_EXT for f in files)


def applicable(ws, step) -> List[str]:
    """Files this step must still produce in file mode ([] = use the normal tool loop)."""
    files = [f.strip() for f in (step.files or []) if f and f.strip()]
    if not files or any(Path(f).suffix.lower() not in TEXT_EXT for f in files):
        return []
    todo = []
    for f in files:
        p = Path(ws) / f
        if not (p.is_file() and p.stat().st_size >= write_guard.MIN_CHARS) or is_append_step(ws, step, f):
            todo.append(f)
    return todo


def build_prompt(goal: str, step, rel: str, ctx: str, quality: str, correction: str = "", append: bool = False) -> str:
    req = (step.instruction or step.title)[:1600]
    parts = [f"GOAL: {goal[:420].strip()}", f"STEP: {step.title}", f"REQUIREMENTS:\n{req}"]
    if ctx:
        parts.append(ctx)
    if quality:
        parts.append(quality)
    parts.append(reply_line(rel, append))
    if correction:
        parts.append(correction)
    return "\n\n".join(parts)
