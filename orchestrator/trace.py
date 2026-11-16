"""Per-agent transcripts, private memory, Brain/Hands token split and the cross-read guard.

One event bus feeds everything: `events.emit` -> this recorder -> `.tandem/agents/<id>/transcript.jsonl`
(one enriched record per event: agent_id, parent_id, role, model, side, type, payload, t). The Agent
Map, the detail view and a restarted app all read these files, so the tree survives a crash.

side: "brain" = the cloud / planner / reviewer model, "hands" = the local coder model.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from orchestrator import events

AGENTS_DIR = "agents"
_lock = threading.RLock()
_active: Optional["Trace"] = None


def side_of(model_role: str) -> str:
    return "brain" if model_role in ("cloud", "review", "planner", "reviewer") else "hands"


class Trace:
    def __init__(self, state_dir, gs=None):
        self.root = Path(state_dir) / AGENTS_DIR
        self.root.mkdir(parents=True, exist_ok=True)
        self.gs = gs
        self.tokens: Dict[str, Dict[str, int]] = {}
        self.blocked: List[dict] = []
        self.models: Dict[str, Dict[str, str]] = {}
        self._fh: Dict[str, object] = {}
        self._load_tokens()

    # ── paths ───────────────────────────────────────────────────────────────────────
    def dir(self, aid: str) -> Path:
        d = self.root / aid
        d.mkdir(parents=True, exist_ok=True)
        return d

    def transcript_path(self, aid: str) -> Path:
        return self.dir(aid) / "transcript.jsonl"

    def memory_path(self, aid: str) -> Path:
        d = self.dir(aid) / "memory"
        d.mkdir(parents=True, exist_ok=True)
        return d / "MEMORY.md"

    def spawn_path(self, aid: str) -> Path:
        return self.dir(aid) / "spawn.md"

    # ── recording ───────────────────────────────────────────────────────────────────
    def _meta(self, aid: str) -> dict:
        a = (self.gs.agents.get(aid) if self.gs else None) or {}
        return {"parent_id": a.get("parent", ""), "role": a.get("role", aid),
                "model": a.get("model_label", ""), "model_role": a.get("model_role", "")}

    def record(self, aid: str, type_: str, side: str = "", **payload) -> dict:
        m = self._meta(aid)
        rec = {"t": time.time(), "agent_id": aid, "parent_id": m["parent_id"], "role": m["role"], "model": m["model"],
               "side": side, "type": type_, "payload": payload}
        line = json.dumps(rec, ensure_ascii=False)
        with _lock:
            with open(self.transcript_path(aid), "a", encoding="utf-8") as f:
                f.write(line + "\n")
        return rec

    def on_event(self, ev: dict) -> None:
        """events.subscribe callback. Only events about a known agent are recorded."""
        aid = ev.get("agent") or ""
        known = bool(aid) and self.gs is not None and aid in self.gs.agents
        if ev.get("kind") == "model_call" and aid and not known:
            # enhancer / analyst / pm calls: counted for the main agent's "tokens in context"
            t = self.tokens.setdefault(aid, {"brain": 0, "hands": 0})
            t[side_of(str(ev.get("role") or ""))] += int(ev.get("tokens_in") or 0) + int(ev.get("tokens_out") or 0)
            self._save_tokens()
            return
        if not known:
            return
        kind = ev.get("kind")
        data = {k: v for k, v in ev.items() if k not in ("kind", "agent", "t")}
        side = data.pop("side", "")
        if kind == "model_call":
            side = side_of(str(data.get("role") or ""))
            t = self.tokens.setdefault(aid, {"brain": 0, "hands": 0})
            t[side] += int(data.get("tokens_in") or 0) + int(data.get("tokens_out") or 0)
            self._save_tokens()
            self.models.setdefault(aid, {})[side] = f"{data.get('provider', '')}/{data.get('model', '')}"
        elif kind == "handoff":                              # the receivers get a "handoff received" entry too
            for to in data.get("to") or []:
                if self.gs and to in self.gs.agents:
                    self.record(to, "handoff_received", "", frm=aid, summary=data.get("summary", ""))
        self.record(aid, kind, side, **data)

    # ── tokens ───────────────────────────────────────────────────────────────────────
    def _save_tokens(self) -> None:
        try:
            tmp = self.root / "tokens.json.tmp"
            tmp.write_text(json.dumps(self.tokens), encoding="utf-8")
            tmp.replace(self.root / "tokens.json")
        except OSError:
            pass

    def _load_tokens(self) -> None:
        try:
            self.tokens = json.loads((self.root / "tokens.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.tokens = {}

    def token_split(self, aid: str) -> Dict[str, int]:
        return dict(self.tokens.get(aid) or {"brain": 0, "hands": 0})

    # ── memory ─────────────────────────────────────────────────────────────────────
    def remember(self, aid: str, note: str) -> None:
        p = self.memory_path(aid)
        with _lock:
            with open(p, "a", encoding="utf-8") as f:
                f.write(f"- {note.strip()[:600]}\n")
        self.record(aid, "memory", "", note=note.strip()[:300])

    def memory(self, aid: str) -> str:
        p = self.memory_path(aid)
        return p.read_text(encoding="utf-8") if p.is_file() else ""

    # ── isolation: no agent reads another agent's private files ─────────────────────────────
    def guard_read(self, requester: str, path: str) -> Optional[str]:
        """Returns a refusal message if `requester` tries to read another agent's transcript, memory
        or spawn prompt (and logs it); None when the read is fine."""
        p = str(path).replace("\\", "/")
        marker = f".tandem/{AGENTS_DIR}/"
        if marker not in p:
            return None
        owner = p.split(marker, 1)[1].split("/", 1)[0]
        if owner and owner != requester:
            rec = {"t": time.time(), "requester": requester, "target": owner, "path": p}
            self.blocked.append(rec)
            self.record(requester, "blocked_read", "", target=owner, path=p)
            return (f"Refused to read '{p}': it belongs to agent '{owner}'. Agents are isolated; "
                    "ask the main agent (in your step_done message) for what you need.")
        return None


def attach(state_dir, gs) -> Trace:
    """Create the recorder for this run and subscribe it to the event bus."""
    global _active
    detach()
    _active = Trace(state_dir, gs)
    events.subscribe(_active.on_event)
    return _active


def detach() -> None:
    global _active
    if _active is not None:
        events.unsubscribe(_active.on_event)
        _active = None


def current() -> Optional[Trace]:
    return _active


def read_transcript(state_dir, aid: str, offset: int = 0):
    """(records, new_offset) from a transcript file starting at a byte offset. Used by the UI tailer."""
    p = Path(state_dir) / AGENTS_DIR / aid / "transcript.jsonl"
    if not p.is_file():
        return [], 0
    size = p.stat().st_size
    if size < offset:
        offset = 0
    out = []
    with open(p, "rb") as f:
        f.seek(offset)
        data = f.read()
    end = data.rfind(b"\n")
    if end < 0:
        return [], offset
    for line in data[:end + 1].splitlines():
        try:
            out.append(json.loads(line.decode("utf-8")))
        except ValueError:
            continue
    return out, offset + end + 1
