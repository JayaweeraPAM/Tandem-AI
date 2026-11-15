"""Simple validators: files, contracts, build, unit_tests, command, cli_golden."""
from __future__ import annotations

import re
from pathlib import Path

from orchestrator import contracts, schemas
from orchestrator.validators.services import run_cmd

PLACEHOLDER = re.compile(r"(rest of (the )?code|your code here|\.\.\. ?omitted|TODO: fill|implementation goes here"
                         r"|<!-- ?\.\.\. ?-->)", re.IGNORECASE)


def files(ctx) -> dict:
    """Catch the cheap failures first: nothing written, empty files, placeholder text."""
    agent, rows = ctx.agent, []
    mine = [p for p in ctx.changed if schemas.owns(agent["owned_paths"], p)]
    if agent.get("kind") in ("coder", "structured") and not mine:
        rows.append({"name": "wrote at least one file", "ok": False,
                     "detail": f"nothing was written inside {', '.join(agent['owned_paths'])}"})
    for rel in mine:
        p = Path(ctx.root) / rel
        if not p.exists():
            continue                                  # deleted on this branch
        row = {"name": rel, "ok": True, "detail": ""}
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            rows.append(row)
            continue                                  # binary: existence is enough
        if not text.strip():
            row.update(ok=False, detail="the file is empty")
        else:
            m = PLACEHOLDER.search(text)
            if m:
                row.update(ok=False, detail=f"contains placeholder text: {m.group(0)!r}")
        rows.append(row)
    for out in agent.get("outputs") or []:
        rel = schemas.norm_path(out)
        if rel and not (Path(ctx.root) / rel).exists():
            rows.append({"name": f"output {rel}", "ok": False, "detail": "promised output does not exist"})
    failed = [r for r in rows if not r["ok"]]
    return schemas.make_report("files", agent["id"], not failed, ctx.mode, checks=rows,
                               evidence="\n".join(f"{r['name']}: {r['detail']}" for r in failed),
                               suggested_fixes=["Write every file in full with write_file; no placeholders"] if failed else [])


def contracts_check(ctx) -> dict:
    names = [Path(c).name for c in ctx.graph_contracts]
    problems, rows = contracts.validate_contracts(
        ctx.contracts_dir, need_api="openapi.json" in names, need_ui="ui_checks.json" in names,
        need_cli="cli_checks.json" in names)
    for n in names:
        if not (ctx.contracts_dir / n).is_file():
            problems.append(f"contracts/{n} is listed in the graph but was not written")
    return schemas.make_report("contracts", ctx.agent["id"], not problems, ctx.mode, checks=rows,
                               evidence="\n".join(problems),
                               suggested_fixes=["Fix each problem listed; every API operation needs a 2xx check"]
                               if problems else [])


def _service_commands(ctx, keys, validator_id, nothing="nothing configured"):
    try:
        runtime = contracts.load(ctx.contracts_dir / "runtime.json")
    except contracts.ContractError as e:
        return schemas.make_report(validator_id, ctx.agent["id"], False, ctx.mode, evidence=str(e))
    svc = contracts.service(runtime, ctx.agent["role"]) or contracts.service(runtime, ctx.agent["id"])
    cmds = [(k, svc[k]) for k in keys if svc.get(k)]
    if not cmds:
        return schemas.make_report(validator_id, ctx.agent["id"], True, ctx.mode, skipped=nothing)
    cwd = Path(ctx.root) / (svc.get("cwd") or ".")
    commands, rows, evidence = [], [], ""
    for key, cmd in cmds:
        code, out, how = run_cmd(cmd, cwd, ctx, commands, role=key)
        ok = code == 0
        rows.append({"name": f"{key}: {cmd}", "ok": ok, "expected": 0, "actual": code if how == "ok" else how,
                     "detail": "" if ok else out[-300:]})
        if not ok:
            evidence = f"$ {cmd}\n{out[-1800:]}"
            break
    failed = [r for r in rows if not r["ok"]]
    fixes = []
    if failed and re.search(r"not recognized|command not found|No such file", evidence):
        fixes.append("The command is not installed on this machine (for npm: install Node.js)")
    elif failed:
        fixes.append("Fix the first error in the output above, then the rest usually follow")
    return schemas.make_report(validator_id, ctx.agent["id"], not failed, ctx.mode, commands, rows, evidence, fixes)


def build(ctx) -> dict:
    return _service_commands(ctx, ("install", "typecheck", "lint", "build"), "build", "no build commands configured")


def unit_tests(ctx) -> dict:
    return _service_commands(ctx, ("test",), "unit_tests", "no test command configured")


def command(ctx) -> dict:
    """Generic: commands listed under runtime.json "commands": {"<agent id>": ["cmd", ...]} must exit 0."""
    try:
        runtime = contracts.load(ctx.contracts_dir / "runtime.json")
    except contracts.ContractError as e:
        return schemas.make_report("command", ctx.agent["id"], False, ctx.mode, evidence=str(e))
    cmds = (runtime.get("commands") or {}).get(ctx.agent["id"]) or (runtime.get("commands") or {}).get(ctx.agent["role"]) or []
    if not cmds:
        return schemas.make_report("command", ctx.agent["id"], True, ctx.mode, skipped="no commands configured")
    commands, rows, evidence = [], [], ""
    for cmd in cmds:
        code, out, how = run_cmd(cmd, ctx.root, ctx, commands)
        rows.append({"name": cmd, "ok": code == 0, "expected": 0, "actual": code if how == "ok" else how,
                     "detail": "" if code == 0 else out[-300:]})
        if code != 0:
            evidence += f"$ {cmd}\n{out[-900:]}\n"
    failed = [r for r in rows if not r["ok"]]
    return schemas.make_report("command", ctx.agent["id"], not failed, ctx.mode, commands, rows, evidence)


def cli_golden(ctx) -> dict:
    """Run commands with fixtures and compare against expectations (exit code, text, regex, metric)."""
    try:
        cases = contracts.load(ctx.contracts_dir / "cli_checks.json").get("cases") or []
    except contracts.ContractError as e:
        return schemas.make_report("cli_golden", ctx.agent["id"], False, ctx.mode, evidence=str(e))
    commands, rows = [], []
    for i, c in enumerate(cases):
        if ctx.stop():
            break
        code, out, how = run_cmd(c["cmd"], Path(ctx.root) / (c.get("cwd") or "."), ctx, commands,
                                 timeout=float(c.get("timeout") or 120))
        problems = []
        want = c.get("expect_exit", 0)
        if how != "ok":
            problems.append(how)
        elif code != want:
            problems.append(f"exit code {code}, expected {want}")
        for s in c.get("expect_stdout_contains") or []:
            if str(s) not in out:
                problems.append(f"output does not contain {s!r}")
        if c.get("expect_stdout_regex") and not re.search(c["expect_stdout_regex"], out, re.S):
            problems.append(f"output does not match /{c['expect_stdout_regex']}/")
        if c.get("expect_stdout_equals_file"):
            gold = Path(ctx.root) / c["expect_stdout_equals_file"]
            if not gold.is_file():
                problems.append(f"golden file {c['expect_stdout_equals_file']} is missing")
            elif gold.read_text(encoding="utf-8").strip() != out.strip():
                problems.append("output differs from the golden file")
        if c.get("expect_file"):
            if not (Path(ctx.root) / c["expect_file"]).exists():
                problems.append(f"expected file {c['expect_file']} was not produced")
        m = c.get("metric")
        if isinstance(m, dict) and m.get("regex"):
            found = re.search(m["regex"], out)
            if not found:
                problems.append(f"metric /{m['regex']}/ not found in the output")
            else:
                val = float(found.group(1))
                if "min" in m and val < float(m["min"]):
                    problems.append(f"metric {val} is below the minimum {m['min']}")
                if "max" in m and val > float(m["max"]):
                    problems.append(f"metric {val} is above the maximum {m['max']}")
        rows.append({"name": c.get("name") or f"case {i + 1}: {c['cmd']}", "ok": not problems,
                     "expected": want, "actual": code, "detail": "; ".join(problems) + (f" | output: {out[-200:]!r}" if problems else "")})
    failed = [r for r in rows if not r["ok"]]
    return schemas.make_report("cli_golden", ctx.agent["id"], bool(rows) and not failed, ctx.mode, commands, rows,
                               "\n".join(f"{r['name']}: {r['detail']}" for r in failed) or
                               ("" if rows else "no cases in cli_checks.json"))
