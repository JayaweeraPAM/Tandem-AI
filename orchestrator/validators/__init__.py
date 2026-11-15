"""Validator runner. Validators are code that starts real processes and reports real exit codes;
a model never reports its own validation. Each returns a ValidationReport (schemas.make_report)."""
from __future__ import annotations

import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

from orchestrator import schemas

IDS = ("files", "contracts", "build", "unit_tests", "command", "cli_golden", "http_api", "ui_smoke")


@dataclass
class VCtx:
    agent: dict                       # the agent dict from the graph
    root: Path                        # directory to validate (the agent's worktree, or main for QA)
    mode: str = "real"                # "mock" while a soft dependency has not handed off yet
    stop: Callable[[], bool] = lambda: False
    changed: List[str] = field(default_factory=list)       # paths this branch changed vs the base
    graph_contracts: List[str] = field(default_factory=list)
    reports_dir: Optional[Path] = None

    @property
    def contracts_dir(self) -> Path:
        return Path(self.root) / "contracts"


def run(validator_id: str, ctx: VCtx) -> dict:
    """Run one validator. A crash inside a validator is a failed report, never a pass."""
    from orchestrator.validators import basic, http_api, ui_smoke
    from orchestrator.validators.services import ValidatorFail
    table = {"files": basic.files, "contracts": basic.contracts_check, "build": basic.build,
             "unit_tests": basic.unit_tests, "command": basic.command, "cli_golden": basic.cli_golden,
             "http_api": http_api.run, "ui_smoke": ui_smoke.run}
    t0 = time.time()
    fn = table.get(validator_id)
    if fn is None:
        return schemas.make_report(validator_id, ctx.agent["id"], False,
                                   evidence=f"unknown validator '{validator_id}'")
    try:
        rep = fn(ctx)
    except ValidatorFail as e:
        rep = schemas.make_report(validator_id, ctx.agent["id"], False, ctx.mode, e.commands, e.checks,
                                  f"{e}\n{e.evidence}".strip(), e.fixes)
    except Exception as e:
        rep = schemas.make_report(validator_id, ctx.agent["id"], False, ctx.mode,
                                  evidence=f"validator crashed: {type(e).__name__}: {e}\n"
                                           + traceback.format_exc()[-1200:])
    rep["duration_ms"] = int((time.time() - t0) * 1000)
    return rep


def summary_line(rep: dict) -> str:
    n = len(rep.get("checks") or [])
    ok = sum(1 for c in rep.get("checks") or [] if c.get("ok"))
    tail = f" ({ok}/{n} checks)" if n else ""
    mode = " [mock]" if rep.get("mode") == "mock" else ""
    skipped = f" - {rep['skipped']}" if rep.get("skipped") else ""
    return f"{rep['validator']}{mode}: {'PASS' if rep['passed'] else 'FAIL'}{tail}{skipped}"


def evidence_for_agent(reports: List[dict], limit: int = 2200) -> str:
    """Trimmed failure evidence to hand back to the owning agent."""
    parts = []
    for rep in reports:
        if rep["passed"]:
            continue
        lines = [f"VALIDATOR {rep['validator']} FAILED"]
        for c in rep.get("checks") or []:
            if not c.get("ok"):
                exp = f" expected {c['expected']} got {c['actual']}" if "expected" in c else ""
                lines.append(f"  x {c.get('name', '')}{exp}: {str(c.get('detail', ''))[:220]}")
        if rep.get("evidence"):
            lines.append("Evidence:\n" + rep["evidence"][-900:])
        if rep.get("suggested_fixes"):
            lines.append("Suggested fixes: " + "; ".join(rep["suggested_fixes"][:4]))
        parts.append("\n".join(lines))
    text = "\n\n".join(parts)
    return text if len(text) <= limit else text[:limit] + "\n... (trimmed)"
