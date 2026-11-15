"""One event stream for the orchestrator. Each event goes to: the session log and Model Monitor
bus (monitor.bus), the run's own .tandem/events.jsonl, and any subscribed listener (the UI)."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional

import redact
from monitor import bus

_lock = threading.Lock()
_listeners: List[Callable[[dict], None]] = []
_file: Optional[Path] = None


def subscribe(fn: Callable[[dict], None]) -> None:
    with _lock:
        if fn not in _listeners:
            _listeners.append(fn)


def unsubscribe(fn) -> None:
    with _lock:
        if fn in _listeners:
            _listeners.remove(fn)


def set_log_file(path) -> None:
    global _file
    with _lock:
        _file = Path(path) if path else None


def emit(kind: str, agent: str = "", **data) -> dict:
    """kind examples: pipeline, agent_state, queued, step, tool, validation, handoff, merge,
    contract, escalation, pm, budget, done."""
    ev = {"t": time.time(), "kind": kind, "agent": agent}
    for k, v in data.items():
        ev[k] = redact.redact(v) if isinstance(v, str) else v
    try:
        bus.emit("orch", "orch", kind=kind, agent=agent,
                 **{k: v for k, v in ev.items() if k not in ("t", "kind", "agent")})
    except Exception:
        pass
    with _lock:
        listeners = list(_listeners)
        if _file is not None:
            try:
                with open(_file, "a", encoding="utf-8") as f:
                    f.write(json.dumps(ev, ensure_ascii=False, default=str) + "\n")
            except OSError:
                pass
    for fn in listeners:
        try:
            fn(ev)
        except Exception:
            pass
    return ev
