"""Handoffs: what an agent passes to the agents that depend on it. Built from facts (files on the
branch, validation reports, runtime contract), plus the agent's own short closing message."""
from __future__ import annotations

import json
from pathlib import Path
from typing import List

from orchestrator import contracts, schemas, validators


def build(agent: dict, to: List[str], artifacts: List[str], reports: List[dict], message: str,
          contracts_dir) -> dict:
    validated = []
    for r in reports:
        n = len(r.get("checks") or [])
        ok = sum(1 for c in r.get("checks") or [] if c.get("ok"))
        how = (f"{ok}/{n} checks" if n else "ran") + (" against a contract mock" if r.get("mode") == "mock" else
                                                      " on real processes")
        if r.get("skipped"):
            how = r["skipped"]
        validated.append({"validator": r["validator"], "passed": r["passed"], "how": how})
    facts = {}
    rt = contracts.load_optional(Path(contracts_dir) / "runtime.json") if (Path(contracts_dir) / "runtime.json").is_file() else None
    if rt:
        svc = contracts.service(rt, agent["role"])
        facts = {k: svc[k] for k in ("cwd", "start", "port_env", "health", "dir", "served_by", "build") if svc.get(k)}
    summary = (message or "").strip() or (f"{agent['id']} finished: " + "; ".join(agent["responsibilities"])[:300])
    expectations = []
    if agent["role"] == "backend":
        expectations.append("Start the API with the command in contracts/runtime.json and call it exactly as "
                            "contracts/openapi.json defines; report any mismatch instead of working around it")
    if agent["role"] == "architect":
        expectations.append("Treat contracts/ as read-only; request changes with the contract_change tool")
    if agent["role"] == "frontend":
        expectations.append("The UI exposes the selectors in contracts/ui_checks.json")
    return schemas.make_handoff(agent["id"], to, artifacts, summary, validated,
                                known_issues=[validators.summary_line(r) for r in reports if not r["passed"]],
                                next_expectations=expectations, facts=facts)


def save(state_dir, handoff: dict) -> Path:
    d = Path(state_dir) / "handoffs"
    d.mkdir(parents=True, exist_ok=True)
    p = d / f"{handoff['from']}.json"
    p.write_text(json.dumps(handoff, indent=1, ensure_ascii=False), encoding="utf-8")
    return p


def for_prompt(handoff: dict, limit: int = 900) -> str:
    v = ", ".join(f"{x['validator']} {'passed' if x['passed'] else 'FAILED'} ({x['how']})" for x in handoff["validated"])
    lines = [f"From {handoff['from']}: {handoff['summary']}",
             f"  validated: {v or 'nothing'}"]
    if handoff["facts"]:
        lines.append("  facts: " + json.dumps(handoff["facts"]))
    if handoff["artifacts"]:
        lines.append("  files: " + ", ".join(handoff["artifacts"][:12]))
    if handoff["known_issues"]:
        lines.append("  known issues: " + "; ".join(handoff["known_issues"]))
    if handoff["next_expectations"]:
        lines.append("  expects of you: " + "; ".join(handoff["next_expectations"]))
    text = "\n".join(lines)
    return text if len(text) <= limit else text[:limit] + " ..."
