"""ui_smoke validator: open the real page in a real browser.

real mode: starts the real backend (and a proxying gateway when the frontend is served separately),
           runs the flows in contracts/ui_checks.json end to end.
mock mode: (the backend has not handed off yet) serves the frontend with a mock API generated from
           the contract; checks that the page loads cleanly and exposes the required selectors.
Both modes fail on console / page errors and on any API request that is not in the contract.
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlparse

from orchestrator import contracts, schemas
from orchestrator.validators.services import (ValidatorFail, new_vars, render, start_backend,
                                              start_gateway)

STEP_TIMEOUT = 8000
STATIC_EXT = (".js", ".css", ".png", ".jpg", ".jpeg", ".svg", ".ico", ".woff", ".woff2", ".map", ".html",
              ".json", ".webp", ".gif", ".ttf")


def _do_step(page, base, step, variables):
    a = step["action"]
    sel = render(step.get("selector", ""), variables)
    if a == "goto":
        page.goto(base + render(step.get("path", "/"), variables), wait_until="load", timeout=15000)
    elif a == "fill":
        page.fill(sel, str(render(step.get("value", ""), variables)), timeout=STEP_TIMEOUT)
    elif a == "click":
        page.click(sel, timeout=STEP_TIMEOUT)
    elif a == "press":
        page.press(sel, step.get("key", "Enter"), timeout=STEP_TIMEOUT)
    elif a == "wait_for" or a == "expect_visible":
        page.wait_for_selector(sel, state="visible", timeout=STEP_TIMEOUT)
    elif a == "expect_hidden":
        page.wait_for_selector(sel, state="hidden", timeout=STEP_TIMEOUT)
    elif a == "expect_text":
        text = str(render(step.get("text", ""), variables))
        loc = page.locator(sel).filter(has_text=text) if sel else page.get_by_text(text)
        loc.first.wait_for(state="visible", timeout=STEP_TIMEOUT)


def _describe(step) -> str:
    bits = [step["action"]] + [str(step[k]) for k in ("path", "selector", "text", "value") if step.get(k)]
    return " ".join(bits)[:90]


def run(ctx) -> dict:
    commands, rows, procs_started = [], [], []
    try:
        runtime = contracts.load(ctx.contracts_dir / "runtime.json")
        ui = contracts.ui_checks(contracts.load(ctx.contracts_dir / "ui_checks.json"))
    except contracts.ContractError as e:
        raise ValidatorFail(f"contract problem: {e}", fixes=["File a contract_change with the architect"])
    doc = contracts.load_optional(ctx.contracts_dir / "openapi.json")
    fe = contracts.service(runtime, "frontend")
    static_dir = Path(ctx.root) / (fe.get("dir") or "frontend")
    if not static_dir.is_dir():
        raise ValidatorFail(f"frontend folder '{fe.get('dir')}' does not exist",
                            fixes=[f"Put the built page (index.html) in {fe.get('dir')}/"])
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return schemas.make_report("ui_smoke", ctx.agent["id"], False, ctx.mode,
                                   evidence="Playwright is not installed, so the UI could not be checked.",
                                   suggested_fixes=["pip install playwright", "python -m playwright install chromium"],
                                   skipped="playwright not installed")
    try:
        if ctx.mode == "mock" or doc is None:
            gw, base = start_gateway(ctx, commands, static_dir=static_dir,
                                     openapi=(ctx.contracts_dir / "openapi.json") if doc else None)
            procs_started.append(gw)
        else:
            be, api = start_backend(ctx, runtime, commands)
            procs_started.append(be)
            if fe.get("served_by") == "backend":
                base = api
            else:
                gw, base = start_gateway(ctx, commands, static_dir=static_dir, proxy=api)
                procs_started.append(gw)

        shots = Path(ctx.reports_dir or ctx.root) / "shots"
        shots.mkdir(parents=True, exist_ok=True)
        variables = new_vars()
        console, api_calls = [], []
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception as e:
                return schemas.make_report("ui_smoke", ctx.agent["id"], False, ctx.mode, commands,
                                           evidence=f"Chromium could not start: {e}",
                                           suggested_fixes=["python -m playwright install chromium"],
                                           skipped="browser not available")
            try:
                for vi, (w, h) in enumerate(ui["viewports"]):
                    if ctx.stop():
                        break
                    context = browser.new_context(viewport={"width": int(w), "height": int(h)})
                    page = context.new_page()
                    page.on("console", lambda m: console.append(m.text) if m.type == "error" else None)
                    page.on("pageerror", lambda e: console.append(f"page error: {e}"))

                    def on_response(resp):
                        req = resp.request
                        if req.resource_type in ("fetch", "xhr"):
                            api_calls.append((req.method, urlparse(req.url).path, resp.status, urlparse(req.url).netloc))
                    page.on("response", on_response)
                    row = {"name": f"page loads at {w}x{h}", "ok": False, "detail": ""}
                    rows.append(row)
                    try:
                        page.goto(base + ui["start_path"], wait_until="load", timeout=15000)
                        try:
                            page.wait_for_load_state("networkidle", timeout=4000)
                        except Exception:
                            pass
                        text = (page.inner_text("body") or "").strip()
                        row["ok"] = bool(text)
                        if not text:
                            row["detail"] = "the page rendered no visible text (blank page)"
                        page.screenshot(path=str(shots / f"{ctx.agent['id']}-{w}x{h}.png"), full_page=True)
                        overflow = page.evaluate("document.documentElement.scrollWidth - window.innerWidth")
                        rows.append({"name": f"no horizontal scroll at {w}x{h}", "ok": overflow <= 4,
                                     "detail": "" if overflow <= 4 else f"content is {overflow}px wider than the screen"})
                    except Exception as e:
                        row["detail"] = str(e).splitlines()[0][:200]
                    if vi == 0 and row["ok"]:
                        for sel in ui["required_selectors"]:
                            n = page.locator(sel).count()
                            rows.append({"name": f"required selector {sel}", "ok": n > 0,
                                         "detail": "" if n else "not found in the page"})
                        if ctx.mode == "mock":
                            rows.append({"name": "flows", "ok": True,
                                         "detail": "skipped in mock mode (run against the real backend after its handoff)"})
                        else:
                            for flow in ui["flows"]:
                                for si, step in enumerate(flow["steps"], 1):
                                    r = {"name": f"{flow['name']} / {si}. {_describe(step)}", "ok": True, "detail": ""}
                                    rows.append(r)
                                    try:
                                        _do_step(page, base, step, variables)
                                    except Exception as e:
                                        r["ok"] = False
                                        r["detail"] = str(e).splitlines()[0][:220]
                                        try:
                                            page.screenshot(path=str(shots / f"{ctx.agent['id']}-fail.png"))
                                        except Exception:
                                            pass
                                        break                  # the rest of this flow depends on it
                            try:
                                page.wait_for_load_state("networkidle", timeout=3000)
                            except Exception:
                                pass
                    context.close()
            finally:
                browser.close()
        logs = "\n".join(pr.output(tail=500) for pr in procs_started if pr.output(tail=10).strip())
    finally:
        for pr in procs_started:
            pr.cleanup()

    real_errors = [c for c in console if not c.startswith("Failed to load resource")]
    rows.append({"name": "no console or page errors", "ok": not real_errors,
                 "detail": " | ".join(dict.fromkeys(real_errors))[:400]})
    origin = urlparse(base).netloc
    if doc is not None:
        seen = set()
        for method, path, status, netloc in api_calls:
            if netloc != origin or path.lower().endswith(STATIC_EXT) or (method, path) in seen:
                continue
            seen.add((method, path))
            op = contracts.match_operation(doc, method, path)
            rows.append({"name": f"UI call {method} {path} is in the contract", "ok": op is not None,
                         "detail": "" if op else "the page calls an endpoint that is not in contracts/openapi.json"})
        bad = sorted({f"{m} {p} -> {s}" for m, p, s, n in api_calls if s >= 500})
        if bad:
            rows.append({"name": "no server errors during the UI run", "ok": False, "detail": "; ".join(bad)[:300]})
    failed = [r for r in rows if not r["ok"]]
    fixes = []
    if any(r["name"].startswith("required selector") for r in failed):
        fixes.append("Add the missing selectors from contracts/ui_checks.json exactly as written (data-testid values)")
    if any("console" in r["name"] for r in failed):
        fixes.append("Fix the JavaScript errors shown above")
    if any(r["name"].startswith("UI call") for r in failed):
        fixes.append("Call only endpoints defined in contracts/openapi.json, with the same method and path")
    if any(" / " in r["name"] for r in failed):
        fixes.append("Make the failing flow step work: the selector must exist, be visible and do what the flow expects")
    evidence = "\n".join(f"{'ok ' if r['ok'] else 'FAIL'} {r['name']}  {r['detail']}" for r in rows)
    if failed and logs.strip():
        evidence += "\n--- server output (tail) ---\n" + logs[-700:]
    return schemas.make_report("ui_smoke", ctx.agent["id"], not failed, ctx.mode, commands, rows, evidence, fixes)
