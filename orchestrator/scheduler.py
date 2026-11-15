"""Model-call scheduler: per-provider concurrency limits with a priority queue.

With 8 GB of VRAM only one local model fits in memory, so ALL local providers share one lane
(default 1 call at a time). Cloud providers get their own lane each (default 3). An agent that
has to wait is reported as "queued: waiting for local model".
"""
from __future__ import annotations

import heapq
import itertools
import threading
from typing import Callable, Dict, Optional

PRIO_PM, PRIO_ESCALATION, PRIO_FIX, PRIO_NORMAL = 0, 1, 2, 3


class Cancelled(Exception):
    pass


class Scheduler:
    def __init__(self, local_limit: int = 1, cloud_limit: int = 3,
                 is_local: Optional[Callable[[str], bool]] = None):
        self.local_limit, self.cloud_limit = max(1, int(local_limit)), max(1, int(cloud_limit))
        self._is_local = is_local or (lambda pid: False)
        self._cv = threading.Condition()
        self._active: Dict[str, int] = {}
        self._queues: Dict[str, list] = {}
        self._waiting: Dict[str, str] = {}        # agent -> reason, for the UI
        self._seq = itertools.count()
        self.max_seen: Dict[str, int] = {}        # peak concurrency per lane (tests, diagnostics)

    def lane(self, provider_id: str) -> str:
        return "local" if self._is_local(provider_id) else f"cloud:{provider_id}"

    def limit(self, lane: str) -> int:
        return self.local_limit if lane == "local" else self.cloud_limit

    def waiting(self) -> Dict[str, str]:
        with self._cv:
            return dict(self._waiting)

    def run(self, provider_id: str, priority: int, agent: str, fn: Callable[[], object],
            stop: Optional[Callable[[], bool]] = None, on_wait: Optional[Callable[[str], None]] = None,
            on_start: Optional[Callable[[], None]] = None):
        """Run fn() when a slot in the provider's lane is free. Lower priority number goes first;
        equal priorities are first come, first served."""
        lane = self.lane(provider_id)
        ticket = (priority, next(self._seq))
        reason = "waiting for local model" if lane == "local" else f"waiting for {provider_id}"
        told = False
        with self._cv:
            q = self._queues.setdefault(lane, [])
            heapq.heappush(q, ticket)
            while not (q[0] == ticket and self._active.get(lane, 0) < self.limit(lane)):
                if not told:
                    told = True
                    self._waiting[agent] = reason
                    if on_wait:
                        on_wait(reason)
                self._cv.wait(0.2)
                if stop and stop():
                    q.remove(ticket)
                    heapq.heapify(q)
                    self._waiting.pop(agent, None)
                    self._cv.notify_all()
                    raise Cancelled()
            heapq.heappop(q)
            self._active[lane] = self._active.get(lane, 0) + 1
            self.max_seen[lane] = max(self.max_seen.get(lane, 0), self._active[lane])
            self._waiting.pop(agent, None)
            self._cv.notify_all()
        if on_start:
            on_start()
        try:
            return fn()
        finally:
            with self._cv:
                self._active[lane] -= 1
                self._cv.notify_all()
