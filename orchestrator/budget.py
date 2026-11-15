"""Budgets: the existing safety limits applied to the whole multi-agent run, a token budget, and
per-agent limits. Nothing is silently cut off: when a limit is reached `gate()` asks the user
Continue / Stop (through the callback it was given)."""
from __future__ import annotations

import threading
import time
from typing import Callable, Dict, Optional


class RunStopped(Exception):
    """The user pressed Stop or declined to continue past a limit."""


class Budget:
    def __init__(self, safety: dict, token_budget: int, ask: Optional[Callable] = None,
                 should_stop: Optional[Callable[[], bool]] = None):
        self.safety = dict(safety)                   # max_steps, max_planner_calls, max_runtime_min, ...
        self.token_budget = int(token_budget or 0)
        self.ask, self.should_stop = ask, should_stop
        self.started = time.time()
        self._lock = threading.Lock()
        self.steps = 0
        self.cloud_calls = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self.consecutive_failures = 0
        self.bonus: Dict[str, float] = {}
        self.agents: Dict[str, dict] = {}            # id -> {"steps","calls","tokens","fix_rounds","limits"}
        self._asking = threading.Lock()

    # -- accounting -------------------------------------------------------------------
    def register(self, agent: str, limits: dict) -> None:
        with self._lock:
            self.agents.setdefault(agent, {"steps": 0, "calls": 0, "tokens": 0, "fix_rounds": 0,
                                           "limits": dict(limits), "bonus": {}})

    def add_step(self, agent: str) -> None:
        with self._lock:
            self.steps += 1
            if agent in self.agents:
                self.agents[agent]["steps"] += 1

    def add_call(self, agent: str, cloud: bool, tokens_in: int = 0, tokens_out: int = 0) -> None:
        with self._lock:
            if cloud:
                self.cloud_calls += 1
            self.tokens_in += int(tokens_in or 0)
            self.tokens_out += int(tokens_out or 0)
            if agent in self.agents:
                self.agents[agent]["calls"] += 1
                self.agents[agent]["tokens"] += int(tokens_in or 0) + int(tokens_out or 0)

    def add_fix_round(self, agent: str) -> int:
        with self._lock:
            self.agents[agent]["fix_rounds"] += 1
            return self.agents[agent]["fix_rounds"]

    def failure(self, failed: bool) -> None:
        with self._lock:
            self.consecutive_failures = self.consecutive_failures + 1 if failed else 0

    @property
    def tokens(self) -> int:
        return self.tokens_in + self.tokens_out

    def snapshot(self) -> dict:
        with self._lock:
            return {"steps": self.steps, "cloud_calls": self.cloud_calls, "tokens": self.tokens,
                    "tokens_in": self.tokens_in, "tokens_out": self.tokens_out,
                    "token_budget": self.token_budget,
                    "runtime_min": round((time.time() - self.started) / 60, 1),
                    "agents": {k: {x: v[x] for x in ("steps", "calls", "tokens", "fix_rounds")}
                               for k, v in self.agents.items()}}

    # -- limits -------------------------------------------------------------------------
    def _lim(self, name: str) -> float:
        return self.safety.get(name, 0) + self.bonus.get(name, 0)

    def hit(self, agent: str = ""):
        """(scope, name, message) for the first limit that is reached, else None."""
        with self._lock:
            if self.steps >= self._lim("max_steps") > 0:
                return "run", "max_steps", f"The run has taken {self.steps} agent steps (limit {self._lim('max_steps'):g})."
            if self.cloud_calls >= self._lim("max_planner_calls") > 0:
                return "run", "max_planner_calls", (f"Cloud models have been called {self.cloud_calls} times "
                                                    f"(limit {self._lim('max_planner_calls'):g}).")
            minutes = (time.time() - self.started) / 60
            if minutes >= self._lim("max_runtime_min") > 0:
                return "run", "max_runtime_min", f"The run has been going for {minutes:.0f} minutes (limit {self._lim('max_runtime_min'):g})."
            if self.consecutive_failures >= self._lim("max_consecutive_failures") > 0:
                return "run", "max_consecutive_failures", (f"{self.consecutive_failures} agent rounds in a row have failed "
                                                           f"(limit {self._lim('max_consecutive_failures'):g}).")
            if self.token_budget and self.tokens >= self.token_budget + self.bonus.get("tokens", 0):
                return "run", "tokens", f"The run has used {self.tokens:,} tokens (budget {self.token_budget:,})."
            a = self.agents.get(agent)
            if a:
                lim, b = a["limits"], a["bonus"]
                if a["steps"] >= lim.get("max_steps", 0) + b.get("max_steps", 0) > 0:
                    return agent, "max_steps", f"Agent {agent} has taken {a['steps']} steps (its limit is {lim['max_steps']})."
                if a["calls"] >= lim.get("max_model_calls", 0) + b.get("max_model_calls", 0) > 0:
                    return agent, "max_model_calls", f"Agent {agent} has made {a['calls']} model calls (its limit is {lim['max_model_calls']})."
        return None

    def fix_rounds_left(self, agent: str) -> int:
        a = self.agents[agent]
        return a["limits"].get("max_fix_rounds", 4) + a["bonus"].get("max_fix_rounds", 0) - a["fix_rounds"]

    def extend(self, scope: str, name: str) -> None:
        with self._lock:
            if scope == "run":
                if name == "max_consecutive_failures":
                    self.consecutive_failures = 0
                elif name == "tokens":
                    self.bonus["tokens"] = self.bonus.get("tokens", 0) + self.token_budget
                else:
                    self.bonus[name] = self.bonus.get(name, 0) + self.safety.get(name, 0)
            else:
                a = self.agents[scope]
                a["bonus"][name] = a["bonus"].get(name, 0) + a["limits"].get(name, 0)

    def gate(self, agent: str = "") -> None:
        """Call before spending. Pauses and asks when a limit is reached; raises RunStopped on Stop."""
        if self.should_stop and self.should_stop():
            raise RunStopped("stopped by user")
        while True:
            if not self.hit(agent):
                return
            with self._asking:                       # one dialog at a time, even with several agents
                h = self.hit(agent)                  # another agent's answer may have lifted it already
                if not h:
                    return
                scope, name, msg = h
                if self.should_stop and self.should_stop():
                    raise RunStopped("stopped by user")
                choice = self.ask("Limit reached", f"{msg}\n\nLimit reached. Continue / Stop",
                                  ["Continue", "Stop"]) if self.ask else "Stop"
                if choice != "Continue":
                    raise RunStopped(msg)
                self.extend(scope, name)
