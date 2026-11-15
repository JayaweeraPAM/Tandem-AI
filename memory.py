import json
import os
import re
import hashlib
import datetime
import threading
from pathlib import Path
from typing import List
from config import MEMORY_ROOT

_DEFAULTS = {"folder": "", "sessions": [], "facts": [], "files_created": []}

# Memory is touched from both the Tk main thread and the agent worker thread.
_lock = threading.RLock()


def _folder_key(path: str) -> str:
    safe = re.sub(r"[^\w]", "_", path)[:60]
    h = hashlib.md5(path.encode()).hexdigest()[:8]
    return f"{safe}__{h}"


def memory_file(folder_path: str) -> Path:
    return MEMORY_ROOT / f"{_folder_key(folder_path)}.json"


def _normalize(mem: dict, folder_path: str) -> dict:
    """Guarantee every expected key exists with the right type."""
    if not isinstance(mem, dict):
        mem = {}
    out = {"folder": mem.get("folder") or folder_path}
    for key in ("sessions", "facts", "files_created"):
        val = mem.get(key)
        out[key] = val if isinstance(val, list) else []
    return out


def load_memory(folder_path: str) -> dict:
    with _lock:
        f = memory_file(folder_path)
        if f.exists():
            try:
                return _normalize(json.loads(f.read_text(encoding="utf-8")), folder_path)
            except Exception:
                pass
        return _normalize(dict(_DEFAULTS), folder_path)


def save_memory(folder_path: str, mem: dict) -> None:
    with _lock:
        target = memory_file(folder_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(_normalize(mem, folder_path), indent=2, ensure_ascii=False),
                       encoding="utf-8")
        os.replace(tmp, target)  # atomic: never leaves a half-written memory file


def append_session(folder_path: str, goal: str, turns: List[str]) -> None:
    with _lock:
        mem = load_memory(folder_path)
        mem["sessions"].append({
            "ts": datetime.datetime.now().isoformat(timespec="seconds"),
            "goal": goal,
            "turns": list(turns),
        })
        mem["sessions"] = mem["sessions"][-20:]
        save_memory(folder_path, mem)


def record_file_created(folder_path: str, filepath: str) -> None:
    with _lock:
        mem = load_memory(folder_path)
        if filepath not in mem["files_created"]:
            mem["files_created"].append(filepath)
            save_memory(folder_path, mem)


def build_memory_context(folder_path: str) -> str:
    mem = load_memory(folder_path)
    parts = []
    if mem["facts"]:
        parts.append("== Remembered facts ==")
        parts.extend([f"  • {f}" for f in mem["facts"]])
    if mem["sessions"]:
        parts.append("\n== Recent sessions ==")
        for s in mem["sessions"][-5:]:
            parts.append(f"[{s.get('ts', '?')}] Goal: {s.get('goal', '')}")
            for turn in (s.get("turns") or [])[-4:]:
                parts.append(f"    {turn}")
    if mem["files_created"]:
        parts.append("\n== Files created ==")
        parts.extend([f"  • {fp}" for fp in mem["files_created"]])
    return "\n".join(parts) if parts else ""
