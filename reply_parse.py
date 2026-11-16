"""Turns a coder reply into exactly ONE tool call.

Preferred format for file writes (a 7B model handles raw text far better than JSON-escaped text):

    <<<TOOL write_file path="index.html">>>
    ...raw file...
    <<<END>>>

Small tools stay one-line JSON. Only the first tool call is used; a second one is reported so the
model can be told "one tool per reply". A block with no <<<END>>>, or JSON that does not parse, is
reported as truncated and is never executed."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

HEAD_RE = re.compile(r'<<<\s*TOOL\s+([A-Za-z_]+)((?:\s+[A-Za-z_]+\s*=\s*"[^"]*")*)\s*>>>')
ATTR_RE = re.compile(r'([A-Za-z_]+)\s*=\s*"([^"]*)"')
END = "<<<END>>>"
FENCE_LINE = re.compile(r"^\s*```[A-Za-z0-9_+-]*\s*$")


@dataclass
class Parsed:
    tool_json: str = ""          # normalised JSON for execute_tool ("" when nothing usable)
    tool: str = ""
    kind: str = "none"           # delimited | json | none
    truncated: bool = False
    multi: bool = False
    note: str = ""               # a problem to tell the model about


def strip_fences(body: str) -> str:
    """Remove a code fence the model wrapped around raw file content (defensive)."""
    lines = body.strip("\n").split("\n")
    if lines and FENCE_LINE.match(lines[0]):
        lines = lines[1:]
    if lines and FENCE_LINE.match(lines[-1]):
        lines = lines[:-1]
    return "\n".join(lines)


def parse_reply(text: str) -> Parsed:
    t = text or ""
    if "</think>" in t:
        t = t.split("</think>")[-1]
    t = t.strip()
    m = HEAD_RE.search(t)
    if m:
        return _delimited(t, m)
    return _json(t)


def _delimited(t: str, m) -> Parsed:
    name = m.group(1)
    attrs = dict(ATTR_RE.findall(m.group(2) or ""))
    rest = t[m.end():]
    end = rest.find(END)
    p = Parsed(kind="delimited", tool=name)
    body = rest if end < 0 else rest[:end]
    if end < 0:
        p.truncated = True
        p.note = "Your reply was cut off (no <<<END>>>). Resend the complete file, in smaller files if it is long."
    after = "" if end < 0 else rest[end + len(END):]
    if HEAD_RE.search(after) or re.search(r'\{\s*"tool"\s*:', after):
        p.multi = True
    if body.startswith("\r\n"):
        body = body[2:]
    elif body.startswith("\n"):
        body = body[1:]
    body = strip_fences(body) if FENCE_LINE.match(body.strip("\n").split("\n")[0] or "") else body
    body = body.rstrip("\n") + ("\n" if body.strip() else "")
    data = {"tool": name, **attrs}
    if name == "write_file":
        data["content"] = body
    elif body.strip():
        data["content"] = body
    p.tool_json = "" if p.truncated else json.dumps(data, ensure_ascii=False)
    return p


def _json(t: str) -> Parsed:
    t2 = t.replace("```json", "").replace("```", "").strip()
    i = t2.find("{")
    p = Parsed(kind="none")
    if i < 0:
        return p
    p.kind = "json"
    try:
        obj, end = json.JSONDecoder(strict=False).raw_decode(t2[i:])
    except ValueError:
        # a JSON-looking tool call that does not parse: truncated, never "repaired"
        if re.search(r'"tool"\s*:', t2[i:]):
            p.truncated = True
            p.note = ("Your reply was cut off or is not valid JSON. Resend the complete file "
                      "(use the <<<TOOL write_file path=\"...\">>> ... <<<END>>> format).")
        return p
    if not isinstance(obj, dict) or "tool" not in obj:
        return p
    p.tool = str(obj.get("tool") or "")
    p.tool_json = json.dumps(obj, ensure_ascii=False)
    if re.search(r'\{\s*"tool"\s*:', t2[i + end:]) or HEAD_RE.search(t2[i + end:]):
        p.multi = True
    return p
