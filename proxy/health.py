"""Health payload and the request log Tandem's Model Monitor reads.

Every /v1/messages request gets a record (start, upstream model, time to first token, duration, the
usage the UPSTREAM reported, tool calls, stop reason, errors). Tandem polls GET /tandem/events?after=N
and shows them as proxy / upstream activity. Records hold metadata only, never prompts or keys.
"""
from __future__ import annotations

import collections
import itertools
import os
import threading
import time
from typing import List

from . import config

MAX_EVENTS = 2000


class RequestLog:
    def __init__(self):
        self._lock = threading.Lock()
        self._seq = itertools.count(1)
        self._ids = itertools.count(1)
        self._events = collections.deque(maxlen=MAX_EVENTS)
        self.totals = {"requests": 0, "errors": 0, "input_tokens": 0, "output_tokens": 0}
        self.active = 0

    def start(self, **fields) -> dict:
        rec = {"id": f"req_{int(time.time() * 1000)}_{os.getpid()}_{next(self._ids)}", "status": "running",
               "t_start": time.time(), "ttft_ms": None, **fields}
        with self._lock:
            self.totals["requests"] += 1
            self.active += 1
        self.publish("request_start", rec)
        return rec

    def finish(self, rec: dict) -> None:
        rec["duration_ms"] = int((time.time() - rec["t_start"]) * 1000)
        if rec.get("status") == "running":
            rec["status"] = "ok"
        with self._lock:
            self.active = max(0, self.active - 1)
            if rec["status"] == "error":
                self.totals["errors"] += 1
            # counted once, here, and only what the upstream actually reported
            self.totals["input_tokens"] += int(rec.get("input_tokens") or 0)
            self.totals["output_tokens"] += int(rec.get("output_tokens") or 0)
        self.publish("request_end", rec)

    def publish(self, kind: str, rec: dict) -> None:
        with self._lock:
            self._events.append({"seq": next(self._seq), "kind": kind, "t": time.time(), **dict(rec)})

    def since(self, after: int = 0, limit: int = 500) -> List[dict]:
        with self._lock:
            return [e for e in self._events if e["seq"] > after][:limit]

    @property
    def last_seq(self) -> int:
        with self._lock:
            return self._events[-1]["seq"] if self._events else 0


def health_payload(upstream: dict, log: RequestLog, started_at: float) -> dict:
    """Public (no token needed): enough to tell Tandem's proxy from another program on the port.
    No secrets and no upstream URL here."""
    return {"service": config.SERVICE_NAME, "status": "ok", "version": config.VERSION, "pid": os.getpid(),
            "endpoint": config.BASE_URL, "uptime_s": int(time.time() - started_at),
            "upstream_configured": bool(upstream.get("base_url") and upstream.get("model")),
            "active_requests": log.active}


def status_payload(upstream: dict, log: RequestLog, started_at: float, has_key: bool) -> dict:
    """Token-protected detail for Tandem's settings panel."""
    p = health_payload(upstream, log, started_at)
    p.update({"upstream": {k: upstream.get(k) for k in ("provider_id", "provider_name", "adapter", "base_url",
                                                         "model", "needs_key", "timeout", "max_tokens_cap")},
              "credential": ("not needed" if not upstream.get("needs_key") else ("saved" if has_key else "missing")),
              "totals": dict(log.totals), "last_seq": log.last_seq})
    return p
