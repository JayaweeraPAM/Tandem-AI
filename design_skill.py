"""The design playbook: a plain editable markdown file injected into planner/coder prompts.

Precedence (first one that exists and is readable wins; missing sources are silent):
  1. the override path set in Settings > Design
  2. ~/.claude/skills/ui-ux-pro-max/SKILL.md  (only if present and small enough for a local model)
  3. the bundled skills/ui_ux_pro_max.md
The file is read from disk each time you press Reload (and on first use), so edits take effect
without restarting. design_intel.py separately uses the same ~/.claude skill's search catalogue
for a generated per-build palette/font pairing when it is installed.
"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Optional

import settings

BUNDLED = Path(__file__).resolve().parent / "skills" / "ui_ux_pro_max.md"
CLAUDE_SKILL_DIR = Path.home() / ".claude" / "skills" / "ui-ux-pro-max"
SOFT_WORD_LIMIT = 1500          # bundled skill target for a small local model
CLAUDE_WORD_LIMIT = 2500        # a bigger ambient skill is ignored rather than truncated

_lock = threading.Lock()
_state = {"text": None, "source": "", "path": "", "words": 0, "note": ""}


def _read(p: Path) -> Optional[str]:
    try:
        if p.is_dir():
            for name in ("SKILL.md", "ui_ux_pro_max.md", "skill.md"):
                if (p / name).is_file():
                    p = p / name
                    break
            else:
                return None
        if p.is_file():
            t = p.read_text(encoding="utf-8", errors="replace").strip()
            return t or None
    except OSError:
        pass
    return None


def _strip_front_matter(t: str) -> str:
    if t.startswith("---"):
        end = t.find("\n---", 3)
        if end != -1:
            return t[end + 4:].strip()
    return t


def _load() -> dict:
    override = (settings.get().design.get("skill_path") or "").strip()
    note = ""
    if override:
        t = _read(Path(override).expanduser())
        if t:
            return {"text": t, "source": "override", "path": override, "note": note}
        note = f"override path not readable ({override}); fell back"
    t = _read(CLAUDE_SKILL_DIR)
    if t:
        t = _strip_front_matter(t)
        if len(t.split()) <= CLAUDE_WORD_LIMIT:
            return {"text": t, "source": "claude skill", "path": str(CLAUDE_SKILL_DIR), "note": note}
    t = _read(BUNDLED)
    if t:
        return {"text": t, "source": "bundled", "path": str(BUNDLED), "note": note}
    return {"text": "", "source": "none", "path": "", "note": note}


def reload() -> dict:
    """Re-read the playbook from disk. Returns info() for the status line."""
    with _lock:
        s = _load()
        s["words"] = len(s["text"].split())
        _state.update(s)
    return info()


def _ensure() -> None:
    if _state["text"] is None:
        reload()


def info() -> dict:
    _ensure()
    with _lock:
        return {k: _state[k] for k in ("source", "path", "words", "note")}


def enabled() -> bool:
    return bool(settings.get().design.get("use_skill", True))


def skill_text() -> str:
    """The playbook for prompts, or '' when the design skill is switched off or missing."""
    if not enabled():
        return ""
    _ensure()
    with _lock:
        return _state["text"] or ""
