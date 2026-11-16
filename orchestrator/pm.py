"""The Project Manager: a deterministic state machine over the agent graph.

Code does the routine work (start agents when their dependencies are done, rebind soft dependants,
merge, detect deadlock and loops, enforce budgets). The cloud model is called only when judgement
is needed: an agent that is still failing after its escalation, a contract change request, an
ambiguous QA failure, and the final done-check.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from orchestrator import agent_runtime, events, library, schemas, validators
from orchestrator.ask import ModelFailed, ask_json
from orchestrator.budget import RunStopped
from orchestrator.enhancer import spec_digest
from orchestrator.scheduler import PRIO_PM

TICK = 0.15
LOOP_LIMIT = 3            # the same failure signature this many times = a loop


def note(rt, gs, text: str) -> None:
    """Record a decision in PROJECT_NOTES.md (shared, short) and the PM log."""
    gs.note(text)
    try:
        p = Path(rt.repo.root) / "PROJECT_NOTES.md"
        with open(p, "a", encoding="utf-8") as f:
            f.write(f"- {text}\n")
    except OSError:
        pass
    events.emit("pm", "pm", text=text)


def graph_brief(gs) -> str:
    return "\n".join(f"- {a['id']} ({a['role']}, {a['model_role']}): {a['state']}"
                     + (f" - {a['detail'][:80]}" if a["detail"] else "")
                     + (f" [fix rounds {a['fix_rounds']}]" if a["fix_rounds"] else "")
                     for a in gs.agents.values())


# ── applying PM operations ─────────────────────────────────────────────────────────

def apply_ops(rt, gs, ops: list, context_agent: str = "") -> None:
    for op in ops:
        kind = op["op"]
        aid = str(op.get("agent") or context_agent or "")
        if kind in ("retry_agent", "route_fix"):
            if aid not in gs.agents:
                note(rt, gs, f"PM op {kind} ignored: unknown agent '{aid}'")
                continue
            text = str(op.get("guidance") or op.get("instruction") or "").strip()
            prev = gs.agent(aid).get("failure") or {}
            evidence = "\n\n".join(x for x in (f"PM GUIDANCE: {text}" if text else "",
                                               prev.get("evidence") or gs.agent(aid).get("evidence") or "") if x)
            rt.budget.agents[aid]["bonus"]["max_fix_rounds"] = \
                rt.budget.agents[aid]["bonus"].get("max_fix_rounds", 0) + 2
            reset = gs.reopen(aid, evidence, "PM: " + (text[:80] or kind))
            note(rt, gs, f"PM {kind} -> {aid}: {text[:160] or 'retry'}" + (f" (re-running {', '.join(reset)} after)" if reset else ""))
        elif kind == "reassign_model":
            mr = str(op.get("model_role") or "").lower()
            if aid in gs.agents and mr in schemas.MODEL_ROLES:
                gs.update(aid, model_role=mr, escalated=False)
                note(rt, gs, f"PM reassigned {aid} to the {mr} model")
                if gs.agent(aid)["state"] == "failed":
                    prev = gs.agent(aid).get("failure") or {}
                    rt.budget.agents[aid]["bonus"]["max_fix_rounds"] = \
                        rt.budget.agents[aid]["bonus"].get("max_fix_rounds", 0) + 2
                    gs.reopen(aid, prev.get("evidence") or "", f"retry on the {mr} model")
        elif kind == "add_agent":
            try:
                agent = op.get("new_agent") or op.get("agent_spec") or {}
                gs.add_agent(agent, op.get("edges") or [])
                new_id = agent.get("id") or agent.get("role")
                rt.budget.register(new_id, gs.agent(new_id)["budget"])
                note(rt, gs, f"PM added agent {new_id}: {str(op.get('reason') or '')[:160]}")
            except Exception as e:
                note(rt, gs, f"PM add_agent rejected: {e}")
        elif kind == "drop_agent":
            if aid in gs.agents and gs.agent(aid)["state"] != "done":
                gs.drop(aid, str(op.get("reason") or "dropped by the PM"))
                note(rt, gs, f"PM dropped {aid}: {str(op.get('reason') or '')[:160]}")
        elif kind == "add_edge":
            frm, to = str(op.get("from") or ""), str(op.get("to") or "")
            if frm in gs.agents and to in gs.agents and frm != to:
                edges = gs.graph["edges"] + [{"from": frm, "to": to, "kind": op.get("kind") or "hard",
                                              "handoff_artifact": ""}]
                try:
                    schemas._check_acyclic(set(gs.agents), edges)
                    gs.graph["edges"] = edges
                    gs.save(static=True)
                    note(rt, gs, f"PM added dependency {frm} -> {to}")
                except schemas.SchemaError as e:
                    note(rt, gs, f"PM add_edge rejected: {e}")
        elif kind in ("approve_contract_change", "reject_contract_change"):
            ccr = next((c for c in gs.ccrs if c["id"] == op.get("id")), None)
            if not ccr or ccr["status"] != "open":
                continue
            ccr["decision_note"] = str(op.get("note") or "")[:400]
            if kind == "reject_contract_change":
                ccr["status"] = "rejected"
                gs.post_message(ccr["from"], f"{ccr['id']} REJECTED: {ccr['decision_note']} Keep to the current contract.", "pm")
                note(rt, gs, f"PM rejected {ccr['id']} from {ccr['from']}: {ccr['decision_note'][:160]}")
            else:
                ccr["status"] = "approved"
                arch = gs.by_role("architect")
                if arch:
                    gs.reopen(arch["id"], f"CONTRACT CHANGE APPROVED ({ccr['id']}, requested by {ccr['from']}).\n"
                                          f"Contract: {ccr['contract']}\nReason: {ccr['reason']}\n"
                                          f"Change to make: {ccr['proposal']}\n"
                                          "Apply exactly this change, keep everything else, and return ALL contract files.",
                              f"applying {ccr['id']}")
                    for a in gs.agents.values():
                        if a["id"] != arch["id"] and a["state"] not in ("dropped",):
                            gs.post_message(a["id"], f"The contracts are changing ({ccr['id']}: {ccr['reason'][:160]}). "
                                                     "Re-read contracts/ before your next file.", "pm")
                note(rt, gs, f"PM approved {ccr['id']} from {ccr['from']}: {ccr['reason'][:160]}")
            events.emit("contract", ccr["from"], ccr=ccr["id"], status=ccr["status"], note=ccr["decision_note"][:200])
            gs.save()
        elif kind == "stop":
            choice = rt.ui.ask_user("The PM recommends stopping", str(op.get("reason") or "no reason given"),
                                    ["Stop", "Continue anyway"])
            if choice == "Stop":
                raise RunStopped("PM: " + str(op.get("reason") or "stopped"))


def ask_pm(rt, gs, situation: str, agent: str = "") -> None:
    """One PM model call for a decision; its operations are validated and applied by code."""
    prompt = "\n\n".join([library.prompt("pm.md"),
                          "=== GOAL ===\n" + rt.spec["goal"],
                          "=== AGENTS ===\n" + graph_brief(gs),
                          "=== BUDGET ===\n" + json.dumps({k: v for k, v in rt.budget.snapshot().items() if k != "agents"}),
                          "=== SITUATION ===\n" + situation,
                          'Reply with ONE raw JSON object: {"ops": [...], "note": "<one sentence>"}'])
    out = ask_json(rt, "cloud", prompt, schemas.validate_pm_ops, agent="pm", priority=PRIO_PM)
    if out["note"]:
        note(rt, gs, "PM: " + out["note"][:200])
    apply_ops(rt, gs, out["ops"], agent)


# ── failures ───────────────────────────────────────────────────────────────────────

def _ui_fault(rows) -> str:
    """Who most likely owns a UI validation failure: 'backend', 'frontend' or '' (unclear)."""
    names = " ".join(r["name"] + " " + r.get("detail", "") for r in rows)
    if "server errors" in names or "-> 5" in names:
        return "backend"
    if any(k in names for k in ("required selector", "console", "is in the contract", "horizontal scroll",
                                "page loads", "blank page")):
        return "frontend"
    return ""


def handle_failure(rt, gs, aid: str, seen: dict) -> None:
    agent = gs.agent(aid)
    f = agent.get("failure") or {"kind": "crash", "reason": agent.get("detail", "")}
    kind = f["kind"]
    sig = (aid, kind, f.get("signature") or f.get("reason", "")[:120])
    seen[sig] = seen.get(sig, 0) + 1
    events.emit("failure", aid, fail_kind=kind, reason=f.get("reason", "")[:300], count=seen[sig])

    if seen[sig] >= LOOP_LIMIT:                                   # loop: stop spending, ask the human
        choice = rt.ui.ask_user(f"{aid} keeps failing the same way",
                                f"{f.get('reason', '')[:500]}\n\nThis has now happened {seen[sig]} times.",
                                ["Try again", "Stop"])
        if choice != "Try again":
            raise RunStopped(f"{aid} is stuck: {f.get('reason', '')[:120]}")
        seen[sig] = 0

    if kind == "llm":                                             # provider failure: never papered over
        if (f.get("data") or {}).get("error_card"):
            rt.ui.show_llm_error(f["data"])
        choice = rt.ui.ask_user(f"{aid}: the model call failed",
                                f"{f.get('reason', '')[:500]}\n\nNothing was substituted. Fix the provider in "
                                "Settings (key, model, fallback) and retry, or stop.", ["Retry", "Stop"])
        if choice != "Retry":
            raise RunStopped(f"model failure in {aid}")
        gs.set_state(aid, "ready", "retrying after a provider failure", failure=None)
        return

    if kind == "qa":                                              # route the fix to the owner
        targets = {}
        for rep in f.get("reports") or []:
            rows = rep.get("failed") or []
            ev = f"QA validator {rep['validator']} failed on the merged result:\n" + "\n".join(
                f"  x {r['name']}: {r.get('detail', '')}" for r in rows)
            if rep["validator"] in ("http_api", "unit_tests"):
                who = gs.by_role("backend")
            elif rep["validator"] == "ui_smoke":
                fault = _ui_fault(rows) or ("frontend" if seen[sig] < 2 else "")
                who = gs.by_role(fault) if fault else None
            elif rep["validator"] in ("cli_golden", "command", "build"):
                who = next((gs.agent(d) for d in gs.deps(aid) if gs.agent(d)["kind"] == "coder"), None)
            else:
                who = None
            if who is None:
                targets = None
                break
            targets.setdefault(who["id"], []).append(ev)
        if targets:
            for target, evs in targets.items():
                rt.budget.agents[target]["bonus"]["max_fix_rounds"] = \
                    rt.budget.agents[target]["bonus"].get("max_fix_rounds", 0) + 2
                gs.reopen(target, "\n\n".join(evs) + "\n\n" + (f.get("evidence") or "")[-1200:], f"fix requested by {aid}")
                note(rt, gs, f"QA failure routed to {target}: " + "; ".join(
                    r["name"] for rep in f.get("reports") or [] for r in rep.get("failed") or [])[:200])
            gs.set_state(aid, "pending", "waiting for the fix", failure=None)
            return
        situation = (f"QA agent {aid} failed on the merged result and it is not clear who owns the fix.\n"
                     f"Evidence:\n{(f.get('evidence') or '')[:1500]}\n"
                     "Decide: route_fix to the agent that owns the bug (give a precise instruction), or stop.")
    elif kind == "merge_conflict":
        situation = (f"Merging agent {aid} into the base conflicted in: {', '.join(f.get('conflicts') or [])}.\n"
                     "Owned paths never overlap, so this is usually a shared file. Decide: retry_agent (it restarts "
                     "from the current base; say which files to leave alone) or stop.")
    elif kind == "review":
        situation = ("The reviewer found high-severity problems:\n" + "\n".join(
            f"- {x['file']}: {x['issue']} (fix: {x['fix']})" for x in f.get("findings") or [])[:1500] +
            "\nDecide: route_fix to the agent that owns each file (owned paths are listed above), or drop_agent "
            f"{aid} if the findings are not real problems.")
    else:
        situation = (f"Agent {aid} ({agent['role']}) failed: {kind}.\nReason: {f.get('reason', '')[:300]}\n"
                     f"Evidence:\n{(f.get('evidence') or f.get('trace') or '')[:1500]}\n"
                     "It has already used its fix rounds, including one on the cloud model. Decide: retry_agent with "
                     "precise guidance, reassign_model, route_fix to another agent if the cause is elsewhere, "
                     "approve a pending contract change, or stop.")
    try:
        before = agent["state"]
        ask_pm(rt, gs, situation, aid)
        if gs.agent(aid)["state"] == "failed" and before == "failed":
            if kind == "review":
                gs.set_state(aid, "pending", "waiting for the fixes", failure=None, evidence="rerun")
            else:
                raise ModelFailed({}, "the PM did not resolve the failure")
    except ModelFailed as e:
        if e.data.get("error_card"):
            rt.ui.show_llm_error(e.data)
        choice = rt.ui.ask_user(f"{aid} failed and the PM could not resolve it",
                                f"{f.get('reason', '')[:300]}\n\nPM: {str(e)[:300]}", ["Retry agent", "Stop"])
        if choice != "Retry agent":
            raise RunStopped(f"{aid} failed: {f.get('reason', '')[:120]}")
        rt.budget.agents[aid]["bonus"]["max_fix_rounds"] = rt.budget.agents[aid]["bonus"].get("max_fix_rounds", 0) + 2
        gs.reopen(aid, f.get("evidence") or "", "retry requested by the user")


def process_ccrs(rt, gs) -> None:
    for ccr in [c for c in gs.ccrs if c["status"] == "open"]:
        ccr["status"] = "deciding"
        situation = (f"Contract change request {ccr['id']} from agent {ccr['from']}:\n"
                     f"Contract: {ccr['contract']}\nReason: {ccr['reason']}\nProposed change: {ccr['proposal']}\n"
                     "Approve only if the contract is wrong or cannot satisfy the spec; reject if the agent can do "
                     f"its job with the contract as written. Reply with approve_contract_change or "
                     f"reject_contract_change (id \"{ccr['id']}\") and a note.")
        try:
            ccr["status"] = "open"
            ask_pm(rt, gs, situation)
            if ccr["status"] == "open":
                ccr["status"] = "rejected"
                ccr["decision_note"] = "no decision from the PM; the current contract stands"
                gs.post_message(ccr["from"], f"{ccr['id']}: no change. Keep to the current contract.", "pm")
        except ModelFailed as e:
            ccr["status"] = "rejected"
            ccr["decision_note"] = f"PM unavailable ({str(e)[:120]}); the current contract stands"
            gs.post_message(ccr["from"], f"{ccr['id']}: not decided (PM unavailable). Keep to the current contract.", "pm")
        gs.save()


# ── the supervision loop ───────────────────────────────────────────────────────────────

def supervise(rt, gs) -> None:
    """Run the graph to completion. Raises RunStopped."""
    from orchestrator import trace
    threads, seen = {}, {}
    trace.attach(rt.state_dir, gs)
    for a in gs.agents.values():
        rt.budget.register(a["id"], a["budget"])
    try:
        while True:
            if rt.stop():
                raise RunStopped("stopped by user")
            rt.budget.gate("")
            for aid in gs.ids():
                a = gs.agent(aid)
                alive = aid in threads and threads[aid].is_alive()
                if alive:
                    continue
                if a.get("stop_req") and a["state"] not in ("done", "dropped"):
                    gs.set_state(aid, "dropped", "stopped by the user")
                    continue
                if aid not in rt.budget.agents:
                    rt.budget.register(aid, a["budget"])         # a freshly spawned sub-agent
                st = a["state"]
                if st == "pending" and gs.hard_ready(aid):
                    gs.set_state(aid, "ready", "dependencies are done")
                elif st == "blocked" and a.get("phase") == "rebind" and not gs.soft_pending(aid):
                    gs.set_state(aid, "ready", "dependency handed off: rebinding to the real service")
                elif st == "failed":
                    handle_failure(rt, gs, aid, seen)
                if gs.agent(aid)["state"] == "ready":
                    t = threading.Thread(target=agent_runtime.run_agent, args=(rt, gs, aid), daemon=True,
                                         name=f"agent-{aid}")
                    threads[aid] = t
                    t.start()
            process_ccrs(rt, gs)
            if gs.all_finished():
                return
            alive = [k for k, t in threads.items() if t.is_alive()]
            states = {a["state"] for a in gs.agents.values()}
            if not alive and not (states & {"ready", "failed", "running", "validating"}):
                stuck = [f"{a['id']}: {a['state']} ({a['detail'][:60]})" for a in gs.agents.values()
                         if a["state"] not in ("done", "dropped")]
                rt.ui.ask_user("The run is stuck", "No agent can make progress:\n" + "\n".join(stuck), ["Stop"])
                raise RunStopped("deadlock: " + "; ".join(stuck)[:200])
            time.sleep(TICK)
    finally:
        if rt.stop() or any(t.is_alive() for t in threads.values()):
            deadline = time.time() + 20
            for t in threads.values():
                t.join(max(0.1, deadline - time.time()))
        gs.save()


# ── done-check and final report ──────────────────────────────────────────────────────────

def evidence_summary(gs) -> str:
    lines = []
    for a in gs.agents.values():
        reps = a.get("last_reports") or []
        lines.append(f"{a['id']} ({a['role']}): {a['state']}; " + ("; ".join(validators.summary_line(r) for r in reps)
                                                                 or "no validators"))
        for r in reps:
            names = [c.get("name", "") for c in (r.get("checks") or []) if c.get("ok")]
            if names and a["kind"] == "validator":
                lines.append("   passing checks: " + ", ".join(names)[:900])
    return "\n".join(lines)


def done_check(rt, gs) -> dict:
    """Map acceptance criteria to evidence (one cloud call). If the PM model is unavailable the
    validation facts still stand; the report says the summary is missing."""
    ac = "\n".join(f"- {c['id']} [{c['check']}]: {c['text']}" + (f" (how: {c['how']})" if c["how"] else "")
                   for c in rt.spec["acceptance_criteria"])
    prompt = "\n\n".join([library.prompt("pm.md"), "=== TASK: FINAL DONE-CHECK ===\n"
                          "Every agent has finished. Decide for each acceptance criterion whether the evidence below "
                          "verifies it. Criteria with check=manual, or with no matching evidence, are \"unverified\". "
                          "Do not claim more than the evidence shows.",
                          "=== SPEC ===\n" + spec_digest(rt.spec, 1500),
                          "=== ACCEPTANCE CRITERIA ===\n" + ac,
                          "=== VALIDATION EVIDENCE (real runs) ===\n" + evidence_summary(gs)[:3500],
                          'Reply with ONE raw JSON object: {"done": true|false, "summary": "<= 120 words", '
                          '"criteria": [{"id": "AC1", "status": "verified|unverified|failed", "evidence": "<which check>"}], '
                          '"follow_ups": ["..."]}'])
    try:
        return ask_json(rt, "cloud", prompt, schemas.validate_done_check, agent="pm", priority=PRIO_PM)
    except ModelFailed as e:
        return {"done": gs.all_finished(), "summary": f"(PM summary unavailable: {str(e)[:160]})",
                "criteria": [{"id": c["id"], "status": "unverified", "evidence": "PM summary unavailable"}
                             for c in rt.spec["acceptance_criteria"]], "follow_ups": [], "pm_failed": True}


def write_final_report(rt, gs, check: dict) -> Path:
    b = rt.budget.snapshot()
    lines = ["# Final report", "", f"**Goal:** {rt.spec['goal']}", "",
             f"**Result:** {'DONE' if check['done'] else 'NOT DONE'}", "", check["summary"], "",
             "## Acceptance criteria", "", "| id | criterion | status | evidence |", "|---|---|---|---|"]
    by_id = {c["id"]: c for c in check["criteria"]}
    for c in rt.spec["acceptance_criteria"]:
        r = by_id.get(c["id"], {"status": "unverified", "evidence": ""})
        lines.append(f"| {c['id']} | {c['text']} | {r['status']} | {r['evidence']} |")
    lines += ["", "## Agents", "", "| agent | role | model | state | fix rounds | validation |", "|---|---|---|---|---|---|"]
    for a in gs.agents.values():
        v = "; ".join(validators.summary_line(r) for r in a.get("last_reports") or []) or "-"
        lines.append(f"| {a['id']} | {a['role']} | {a['model_role']}{' (escalated)' if a.get('escalated') else ''} | "
                     f"{a['state']} | {a['fix_rounds']} | {v} |")
    lines += ["", "## Merges and checkpoints", ""] + [f"- {m['agent']}: {m['tag'] or 'no file changes'} ({m['files']} files)"
                                                     for m in gs.merges]
    lines += ["", "Roll back with: `git reset --hard <checkpoint tag>`", "", "## Contract change requests", ""]
    lines += [f"- {c['id']} from {c['from']}: {c['status']} - {c['reason'][:120]}" for c in gs.ccrs] or ["- none"]
    lines += ["", "## Budget used", "", f"- agent steps: {b['steps']}", f"- cloud calls: {b['cloud_calls']}",
              f"- tokens: {b['tokens']:,} (in {b['tokens_in']:,} / out {b['tokens_out']:,})",
              f"- runtime: {b['runtime_min']} min"]
    if check.get("follow_ups"):
        lines += ["", "## Follow-ups", ""] + [f"- {x}" for x in check["follow_ups"]]
    if gs.pm_log:
        lines += ["", "## PM decisions", ""] + [f"- {x}" for x in gs.pm_log[-40:]]
    rtj = Path(rt.repo.root) / "contracts" / "runtime.json"
    if rtj.is_file():
        try:
            svc = json.loads(rtj.read_text(encoding="utf-8")).get("services", {})
            lines += ["", "## How to run", ""] + [f"- {name}: `{s.get('start')}` in `{s.get('cwd', '.')}`"
                                                  for name, s in svc.items() if s.get("start")]
        except ValueError:
            pass
    p = Path(rt.state_dir) / "final_report.md"
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p
