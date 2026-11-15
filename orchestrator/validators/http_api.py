"""http_api validator: prove the backend against the contract on a live server.

Starts the server on a free port, waits for health, runs every check in contracts/api_checks.json
(status code + response body validated against the OpenAPI schema), then adds generated checks:
secured routes must reject a request without credentials, and every operation in openapi.json
must have been exercised (an unexercised route is probed: 404/405 means it does not exist).
"""
from __future__ import annotations

import requests

from orchestrator import contracts, schemas
from orchestrator.validators.services import ValidatorFail, dig, new_vars, render, start_backend


def _auth_header(auth: str) -> str:
    auth = auth.strip()
    if auth.lower().startswith("bearer "):
        return "Bearer " + auth[7:].strip()
    return auth


def run_checks(base: str, doc: dict, checks: list, stop=lambda: False):
    """Run the scripted checks then the generated ones against `base`. Returns rows."""
    variables = new_vars()
    rows, exercised = [], {}
    sess = requests.Session()
    for c in checks:
        if stop():
            break
        path = render(c["path"], variables)
        headers = {str(k): str(v) for k, v in render(c["headers"], variables).items()}
        if c["auth"]:
            headers["Authorization"] = _auth_header(render(c["auth"], variables))
        body = render(c["json"], variables)
        row = {"name": c["name"], "method": c["method"], "path": path,
               "expected": "/".join(str(s) for s in c["expect_status"]), "actual": None, "ok": False, "detail": ""}
        rows.append(row)
        op = contracts.match_operation(doc, c["method"], path)
        try:
            r = sess.request(c["method"], base + path, headers=headers,
                             json=body if body is not None else None, timeout=20)
        except requests.RequestException as e:
            row["detail"] = f"request failed: {type(e).__name__}: {e}"
            continue
        row["actual"] = r.status_code
        problems = []
        if r.status_code not in c["expect_status"]:
            problems.append(f"body: {r.text[:200]!r}")
        data = None
        if r.content:
            try:
                data = r.json()
            except ValueError:
                data = None
        if op is None:
            problems.append("this method + path is not in openapi.json")
        elif r.status_code in c["expect_status"]:
            rs = op["responses"].get(str(r.status_code)) or op["responses"].get("default")
            if rs is None:
                problems.append(f"status {r.status_code} is not documented for this operation in openapi.json")
            elif rs.get("schema"):
                if data is None:
                    problems.append("the contract defines a JSON body for this status but the response had none")
                else:
                    problems += contracts.validate_value(doc, rs["schema"], data)[:5]
        for var, dotted in c["save"].items():
            val = dig(data, dotted) if data is not None else None
            if val is None:
                problems.append(f"could not read '{dotted}' from the response to save as {{{{{var}}}}}")
            else:
                variables[var] = val
        for dotted, want in c["expect_contains"].items():
            got = dig(data, dotted) if data is not None else None
            if got != render(want, variables):
                problems.append(f"expected {dotted} == {want!r}, got {got!r}")
        row["ok"] = r.status_code in c["expect_status"] and not problems
        row["detail"] = "; ".join(problems)
        if op is not None:
            exercised.setdefault((op["method"], op["path"]), []).append(
                {"path": path, "headers": headers, "json": body, "status": r.status_code, "ok": row["ok"]})

    # generated: secured operations must reject a request with no credentials
    for op in contracts.operations(doc):
        if stop():
            break
        key = (op["method"], op["path"])
        used = exercised.get(key) or []
        if op["secured"]:
            good = next((u for u in used if 200 <= u["status"] < 300 and "Authorization" in u["headers"]), None)
            if good:
                hdrs = {k: v for k, v in good["headers"].items() if k != "Authorization"}
                row = {"name": f"auth required: {op['method']} {op['path']}", "method": op["method"],
                       "path": good["path"], "expected": "401/403", "actual": None, "ok": False, "detail": ""}
                rows.append(row)
                try:
                    r = requests.request(op["method"], base + good["path"], headers=hdrs,
                                         json=good["json"], timeout=20)
                    row["actual"] = r.status_code
                    row["ok"] = r.status_code in (401, 403)
                    if not row["ok"]:
                        row["detail"] = "a secured route answered without credentials"
                except requests.RequestException as e:
                    row["detail"] = f"request failed: {e}"
        if not used:                                   # contract route never exercised: does it exist?
            probe = contracts.check_template_path(op["path"].replace("{", "{{").replace("}", "}}"))
            row = {"name": f"route exists: {op['method']} {op['path']}", "method": op["method"], "path": probe,
                   "expected": "covered by api_checks.json", "actual": None, "ok": False,
                   "detail": "no check in api_checks.json exercises this operation"}
            rows.append(row)
            try:
                r = requests.request(op["method"], base + probe, timeout=20)
                row["actual"] = r.status_code
                if r.status_code in (404, 405):
                    row["detail"] = "the route is in the contract but the server does not implement it"
            except requests.RequestException as e:
                row["detail"] = f"request failed: {e}"
    return rows


def run(ctx) -> dict:
    commands = []
    try:
        doc = contracts.load(ctx.contracts_dir / "openapi.json")
        checks = contracts.api_checks(contracts.load(ctx.contracts_dir / "api_checks.json"))
        runtime = contracts.load(ctx.contracts_dir / "runtime.json")
    except contracts.ContractError as e:
        raise ValidatorFail(f"contract problem: {e}", fixes=["File a contract_change with the architect"])
    proc, base = start_backend(ctx, runtime, commands)
    try:
        rows = run_checks(base, doc, checks, ctx.stop)
        log = proc.output(tail=900)
    finally:
        commands[-1]["exit_code"] = proc.poll()
        proc.cleanup()
    failed = [r for r in rows if not r["ok"]]
    table = "\n".join(f"{'ok ' if r['ok'] else 'FAIL'} {r['method']:6} {r['path']:28} expected {r['expected']:8} "
                      f"got {r['actual']}  {r['name']}" for r in rows)
    fixes = []
    if any("does not implement" in r["detail"] for r in failed):
        fixes.append("Implement every route listed in contracts/openapi.json")
    if any("expected" in r["detail"] or "missing required" in r["detail"] for r in failed):
        fixes.append("Make response bodies match the schemas in contracts/openapi.json exactly (field names and types)")
    if any(r["name"].startswith("auth required") for r in failed):
        fixes.append("Return 401 when the Authorization header is missing or invalid on secured routes")
    if failed and not fixes:
        fixes.append("Compare each failing row with the contract: status code first, then the body")
    evidence = table + ("\n--- server output (tail) ---\n" + log if failed and log.strip() else "")
    return schemas.make_report("http_api", ctx.agent["id"], not failed, ctx.mode, commands, rows, evidence, fixes)
