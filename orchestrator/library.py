"""The editable library: prompts/*.md, templates/roles.json, templates/<project_type>.json.
Plain files loaded at run time; `reload()` re-reads them (Settings has a Reload button)."""
from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Dict

APP = Path(__file__).resolve().parents[1]
PROMPTS = APP / "prompts"
TEMPLATES = APP / "templates"

_lock = threading.Lock()
_cache = {"roles": None, "templates": {}, "prompts": {}, "errors": []}


def reload() -> dict:
    """Re-read everything. Returns {"prompts": n, "templates": n, "roles": n, "errors": [...]}."""
    with _lock:
        errors, roles, templates, prompts = [], {}, {}, {}
        try:
            raw = json.loads((TEMPLATES / "roles.json").read_text(encoding="utf-8"))
            roles = {k: v for k, v in raw.items() if not k.startswith("_") and isinstance(v, dict)}
        except Exception as e:
            errors.append(f"roles.json: {e}")
        for p in sorted(TEMPLATES.glob("*.json")):
            if p.name == "roles.json":
                continue
            try:
                t = json.loads(p.read_text(encoding="utf-8"))
                templates[t.get("project_type") or p.stem] = t
            except Exception as e:
                errors.append(f"{p.name}: {e}")
        for p in sorted(PROMPTS.glob("*.md")):
            try:
                prompts[p.name] = p.read_text(encoding="utf-8").strip()
            except Exception as e:
                errors.append(f"{p.name}: {e}")
        _cache.update(roles=roles, templates=templates, prompts=prompts, errors=errors)
        return {"prompts": len(prompts), "templates": len(templates), "roles": len(roles), "errors": errors}


def _ensure():
    if _cache["roles"] is None:
        reload()


def roles() -> Dict[str, dict]:
    _ensure()
    return _cache["roles"]


def template(project_type: str) -> dict:
    _ensure()
    return _cache["templates"].get(project_type) or {}


def templates() -> Dict[str, dict]:
    _ensure()
    return _cache["templates"]


def prompt(name: str) -> str:
    """Prompt text by file name ('backend.md'). Missing file = empty string (the caller's fixed
    instructions still apply), reported once through errors()."""
    _ensure()
    text = _cache["prompts"].get(name)
    if text is None:
        msg = f"prompt file prompts/{name} is missing"
        if msg not in _cache["errors"]:
            _cache["errors"].append(msg)
        return ""
    return text


def role_prompt(role: str) -> str:
    r = roles().get(role) or {}
    return prompt(r.get("prompt") or f"{role}.md")


def errors():
    _ensure()
    return list(_cache["errors"])
