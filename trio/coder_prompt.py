"""The ONLY way a Coder prompt is built in the trio engine (docs/PLANNER_REVIEWER_CODER.md §3).

`build` accepts a validated FileSpec and, for a fix round, the Reviewer's fix list and the current file.
It has no parameter through which the user goal, the plan, wireframes or any Planner text could arrive,
and it reads only the FileSpec fields listed in CODER_FIELDS."""
from __future__ import annotations

import json
from pathlib import Path
from typing import List, Optional

import file_mode
from trio import schemas

PROMPT_FILE = Path(__file__).resolve().parent.parent / "prompts" / "trio" / "coder.md"
CODER_FIELDS = ("path", "purpose", "must_contain", "exact_values", "behavior", "forbidden", "context_pack",
                "acceptance_checks")


def system_text() -> str:
    try:
        return PROMPT_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return file_mode.SYSTEM_RULES


def _section(title: str, body) -> str:
    if not body:
        return ""
    if isinstance(body, list):
        body = "\n".join(f"- {x}" for x in body)
    elif isinstance(body, dict):
        body = json.dumps(body, indent=1, ensure_ascii=False)
    return f"{title}:\n{body}\n\n"


def build(filespec: dict, fixes: Optional[List[str]] = None, current: Optional[str] = None) -> List[dict]:
    spec = schemas.validate("FileSpec", filespec)
    rel = spec["path"]
    user = (f"FILE: {rel}\nPURPOSE: {spec['purpose']}\n\n"
            + _section("MUST CONTAIN (exact)", spec.get("must_contain"))
            + _section("EXACT VALUES", spec.get("exact_values"))
            + _section("BEHAVIOR", spec.get("behavior"))
            + _section("FORBIDDEN", spec.get("forbidden"))
            + _section("CONTEXT (already written files)", spec.get("context_pack"))
            + _section("IT MUST PASS", spec.get("acceptance_checks")))
    if fixes:
        user += _section("FIX THESE (numbered, from review)", [f"{i}. {f}" for i, f in enumerate(fixes, 1)])
        if current:
            user += f"CURRENT {rel}:\n```\n{current}\n```\n\n"
    user += file_mode.reply_line(rel)
    return [{"role": "system", "content": system_text()}, {"role": "user", "content": user.strip()}]
