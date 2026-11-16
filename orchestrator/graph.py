"""AgentGraph state machine and persistence.

Static graph (.tandem/graph.json) + dynamic state (.tandem/state.json, rewritten after every
transition), so a crashed run can be resumed from disk.

Agent states: pending -> ready -> running -> validating -> done, plus blocked (waiting for a
handoff / decision), failed (the PM must decide) and dropped. "queued" is a display detail of a
running agent that is waiting for a model slot.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

from orchestrator import events, schemas

FINISHED = ("done", "dropped")
DYNAMIC = ("state", "detail", "phase", "mode", "evidence", "handoff", "inbox", "summary", "fix_rounds",
           "escalated", "tokens", "steps", "progress", "started", "finished", "failure", "merged",
           "fresh_wt", "branch", "findings", "last_reports", "queued", "paused", "stop_req", "model_label")


def _fresh() -> dict:
    return {"state": "pending", "detail": "", "phase": "work", "mode": "real", "evidence": "", "handoff": None,
            "inbox": [], "summary": "", "fix_rounds": 0, "escalated": False, "tokens": 0, "steps": 0,
            "progress": 0.0, "started": None, "finished": None, "failure": None, "merged": False,
            "fresh_wt": True, "branch": "", "findings": [], "last_reports": [], "queued": "",
            "paused": False, "stop_req": False, "model_label": ""}


class GraphState:
    def __init__(self, graph: dict, state_dir):
        self.graph = graph
        self.dir = Path(state_dir)
        self.lock = threading.RLock()
        self.agents: Dict[str, dict] = {}
        for a in graph["agents"]:
            self.agents[a["id"]] = {**a, **_fresh()}
        self.ccrs: List[dict] = []
        self.merges: List[dict] = []
        self.pm_log: List[str] = []
        self.report_seq = 0

    # ── queries ──────────────────────────────────────────────────────────────────
    def ids(self) -> List[str]:
        return list(self.agents)

    def agent(self, aid: str) -> dict:
        return self.agents[aid]

    def by_role(self, role: str) -> Optional[dict]:
        return next((a for a in self.agents.values() if a["role"] == role and a["state"] != "dropped"), None)

    def deps(self, aid: str, kind: Optional[str] = None) -> List[str]:
        return [e["from"] for e in self.graph["edges"] if e["to"] == aid and (kind is None or e["kind"] == kind)]

    def dependants(self, aid: str, kind: Optional[str] = None) -> List[str]:
        return [e["to"] for e in self.graph["edges"] if e["from"] == aid and (kind is None or e["kind"] == kind)]

    def all_dependants(self, aid: str) -> List[str]:
        out, todo = [], [aid]
        while todo:
            for d in self.dependants(todo.pop()):
                if d not in out:
                    out.append(d)
                    todo.append(d)
        return out

    def hard_ready(self, aid: str) -> bool:
        return all(self.agents[d]["state"] in FINISHED for d in self.deps(aid, "hard"))

    def soft_pending(self, aid: str) -> List[str]:
        return [d for d in self.deps(aid, "soft") if self.agents[d]["state"] not in FINISHED]

    def all_finished(self) -> bool:
        return all(a["state"] in FINISHED for a in self.agents.values())

    # ── transitions ────────────────────────────────────────────────────────────────
    def set_state(self, aid: str, state: str, detail: str = "", **fields) -> None:
        assert state in schemas.AGENT_STATES, state
        with self.lock:
            a = self.agents[aid]
            a.update(fields)
            a["state"], a["detail"] = state, detail
            if state == "running" and not a["started"]:
                a["started"] = time.time()
            if state in FINISHED:
                a["finished"] = time.time()
                a["progress"] = 1.0
                a["queued"] = ""
            self.save()
        events.emit("agent_state", aid, state=state, detail=detail, role=self.agents[aid]["role"])

    def update(self, aid: str, **fields) -> None:
        with self.lock:
            self.agents[aid].update(fields)

    def fail(self, aid: str, kind: str, reason: str, **extra) -> None:
        self.set_state(aid, "failed", reason[:200], failure={"kind": kind, "reason": reason, **extra})

    def reopen(self, aid: str, evidence: str, detail: str = "fix requested") -> List[str]:
        """Send a finished (or failed) agent back to work with evidence. Validator / review agents
        downstream are reset so they run again afterwards. Returns the agents that were reset."""
        reset = []
        with self.lock:
            a = self.agents[aid]
            a.update(phase="fix", evidence=evidence, failure=None, fresh_wt=True, finished=None)
            for d in self.all_dependants(aid):
                b = self.agents[d]
                if b["kind"] in ("validator", "review") and b["state"] in ("done", "failed", "running", "validating"):
                    b.update(state="pending", detail=f"waiting for {aid} to be fixed", failure=None,
                             phase="work", evidence="", fresh_wt=True, finished=None)
                    reset.append(d)
        self.set_state(aid, "ready", detail)
        return reset

    def post_message(self, aid: str, text: str, frm: str = "user") -> None:
        with self.lock:
            self.agents[aid]["inbox"].append({"from": frm, "text": text.strip()[:1200], "t": time.time()})
            self.save()
        events.emit("message", aid, frm=frm, text=text[:200])

    def add_ccr(self, frm: str, contract: str, reason: str, proposal: str) -> dict:
        with self.lock:
            ccr = {"id": f"ccr-{len(self.ccrs) + 1}", "from": frm, "contract": contract, "reason": reason[:600],
                   "proposal": proposal[:2500], "status": "open", "decision_note": ""}
            self.ccrs.append(ccr)
            self.save()
        events.emit("contract", frm, ccr=ccr["id"], status="open", contract=contract, reason=reason[:200])
        return ccr

    def add_agent(self, agent: dict, edges: List[dict]) -> None:
        with self.lock:
            merged = {"project_type": self.graph.get("project_type", ""),
                      "agents": [{k: v for k, v in a.items() if k not in DYNAMIC} for a in self.agents.values()]
                      + [agent],
                      "edges": self.graph["edges"] + list(edges), "contracts": self.graph["contracts"],
                      "parallel_groups": self.graph["parallel_groups"]}
            from orchestrator import library, validators
            new = schemas.validate_graph(merged, library.roles(), set(validators.IDS))
            self.graph.update(agents=new["agents"], edges=new["edges"])
            for a in new["agents"]:
                if a["id"] not in self.agents:
                    self.agents[a["id"]] = {**a, **_fresh()}
            self.save(static=True)

    def drop(self, aid: str, reason: str = "") -> None:
        self.set_state(aid, "dropped", reason or "dropped by the PM")

    def note(self, text: str) -> None:
        with self.lock:
            self.pm_log.append(text)

    # ── views ────────────────────────────────────────────────────────────────────────
    def snapshot(self) -> dict:
        with self.lock:
            agents = []
            for a in self.agents.values():
                agents.append({k: a.get(k) for k in ("id", "role", "kind", "model_role", "state", "detail",
                                                      "progress", "tokens", "steps", "branch", "fix_rounds",
                                                      "escalated", "mode", "phase", "queued", "owned_paths",
                                                      "validators")}
                              | {"deps": self.deps(a["id"]), "task": a.get("task", "")[:160],
                                 "parent": a.get("parent", ""), "started": a.get("started"),
                                 "finished": a.get("finished"), "paused": a.get("paused", False),
                                 "waiting_on": [d for d in self.deps(a["id"]) if self.agents[d]["state"] not in FINISHED]
                                 if a["state"] in ("pending", "blocked") else [],
                                 "reports": [{"validator": r["validator"], "passed": r["passed"], "mode": r.get("mode")}
                                             for r in a.get("last_reports") or []]})
            return {"agents": agents, "edges": list(self.graph["edges"]),
                    "layers": schemas.topo_layers(self.graph), "ccrs": list(self.ccrs),
                    "merges": list(self.merges), "contracts": list(self.graph["contracts"])}

    # ── persistence ────────────────────────────────────────────────────────────────────
    def save(self, static: bool = False) -> None:
        with self.lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            if static or not (self.dir / "graph.json").exists():
                _atomic(self.dir / "graph.json", self.graph)
            _atomic(self.dir / "state.json", {
                "agents": {aid: {k: a.get(k) for k in DYNAMIC} for aid, a in self.agents.items()},
                "ccrs": self.ccrs, "merges": self.merges, "pm_log": self.pm_log[-200:],
                "report_seq": self.report_seq, "saved": time.time()})

    @classmethod
    def load(cls, state_dir) -> "GraphState":
        d = Path(state_dir)
        graph = json.loads((d / "graph.json").read_text(encoding="utf-8"))
        gs = cls(graph, d)
        st = json.loads((d / "state.json").read_text(encoding="utf-8"))
        for aid, dyn in (st.get("agents") or {}).items():
            if aid in gs.agents:
                gs.agents[aid].update({k: v for k, v in dyn.items() if k in DYNAMIC})
        gs.ccrs, gs.merges = st.get("ccrs") or [], st.get("merges") or []
        gs.pm_log, gs.report_seq = st.get("pm_log") or [], int(st.get("report_seq") or 0)
        for a in gs.agents.values():                     # whatever was mid-flight starts that phase again
            if a["state"] in ("running", "validating"):
                a.update(state="ready", detail="resumed after a restart", queued="")
        return gs


def _atomic(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    os.replace(tmp, path)
