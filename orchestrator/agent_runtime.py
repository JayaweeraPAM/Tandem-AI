"""Per-agent runtime: runs one agent in its own git worktree until its validators pass.

  generate  -> (structured: one JSON call that returns files | coder: the tool loop | review: one call)
  validate  -> ownership check + the agent's validators, run by the validator runner on real processes
  fix loop  -> evidence back to the agent; after repeated local failures the round is escalated to
               the cloud model; after that the PM decides
  integrate -> commit, merge to the base branch, checkpoint tag, handoff

Reuses the existing tool executor (tools.execute_tool) through AgentContext, which stands in for
the UI delegate and carries the per-agent permissions the tool layer enforces.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import design_skill
import settings
import tools
from monitor import bus
from orchestrator import contracts, events, handoff, library, schemas, validators
from orchestrator.ask import ROLE_FOR, ModelFailed, ask_json, call_model
from orchestrator.budget import RunStopped
from orchestrator.enhancer import spec_digest
from orchestrator.scheduler import PRIO_ESCALATION, PRIO_FIX, PRIO_NORMAL, Cancelled
from orchestrator.validators import VCtx
from orchestrator.worktrees import GitError

MAX_HISTORY_TURNS = 6            # the local model's context is small: keep only the last few turns
MAX_TURN_CHARS = 900
MAX_RESULT_CHARS = 2600
ATTEMPT_TOOL_CAP = 30            # tool calls in one generation pass
ATTEMPT_FAIL_AFTER = 4           # consecutive failed tool calls that end a generation pass
MAX_FREE_RETRIES = 4             # replies with no tool call that do not count as work

TOOL_FORMATS = {
    "write_file": '{"tool":"write_file","path":"<path inside your folder>","content":"<the COMPLETE file>"}',
    "read_file": '{"tool":"read_file","path":"contracts/openapi.json"}',
    "edit_file": '{"tool":"edit_file","path":"<file in your folder>","old_string":"<exact current text, unique>",'
                 '"new_string":"<replacement>"}   (prefer this to rewriting an existing file)',
    "grep": '{"tool":"grep","pattern":"<regex>","glob":"*.ts","mode":"content"}',
    "glob": '{"tool":"glob","pattern":"src/**/*.tsx"}',
    "run_command": '{"tool":"run_command","command":"<a command that finishes; never start a server>"}',
    "add_component": '{"tool":"add_component","ids":["SplitText"]}',
    "contract_change": '{"tool":"contract_change","contract":"openapi.json","reason":"<why>","proposal":"<exact change>"}',
    "remember": '{"tool":"remember","note":"<a fact worth keeping for yourself, one line>"}',
    "spawn_subtask": '{"tool":"spawn_subtask","title":"<short name>","task":"<self-contained task>","paths":["<folder inside your paths>/"]}',
    "step_done": '{"tool":"step_done","message":"<what you built and how you checked it, 1-3 sentences>"}',
}
_FAIL_PREFIXES = ("Tool error", "JSON parse error", "Unknown tool", "FAILED", "File not found",
                  "Refused to run", "Command timed out", "Empty response", "Command stopped")


class AgentStopped(Exception):
    """The user stopped this one agent."""


def _gate(rt, gs, agent: dict) -> None:
    """Pause / stop gate. While paused the agent waits in code: zero model tokens."""
    aid = agent["id"]
    announced = False
    while agent.get("paused") and not agent.get("stop_req"):
        if rt.stop():
            raise RunStopped("stopped by user")
        if not announced:
            gs.update(aid, detail="paused")
            events.emit("paused", aid)
            announced = True
        time.sleep(0.3)
    if announced:
        events.emit("resumed", aid)
    if agent.get("stop_req"):
        raise AgentStopped()


class AgentContext:
    """What tools.execute_tool sees instead of the UI. Carries the agent's permissions."""

    def __init__(self, rt, gs, agent: dict, worktree: Path):
        self.rt, self.gs, self.agent = rt, gs, agent
        self.agent_id = agent["id"]
        self.current_workspace_path = str(worktree)
        self.owned_paths = list(agent["owned_paths"])
        self.tools_allowed = list(agent["tools_allowed"])
        # search is read-only, and an exact edit goes through the same owned-path write checks as write_file
        if "read_file" in self.tools_allowed:
            self.tools_allowed += [t for t in ("glob", "grep") if t not in self.tools_allowed]
        if "write_file" in self.tools_allowed and "edit_file" not in self.tools_allowed:
            self.tools_allowed.append("edit_file")
        self.verify_state = {"ok": False, "rejections": 0, "errors": [], "built": False}
        self.written = []
        fe_dir = next((p for p in self.owned_paths if p.endswith("/")), "")
        self.component_root = str(Path(worktree) / fe_dir) if fe_dir else str(worktree)
        S = settings.get()
        stack = json.dumps(getattr(rt, "spec", {}).get("stack", {})).lower()
        use_rb = (agent["role"] == "frontend" and "add_component" in self.tools_allowed
                  and S.reactbits_enabled() and "react" in stack)
        self.design_ctx = {"use_rb": use_rb, "budget": S.reactbits_budget("premium")}
        self.reactbits_installed = set()
        if not use_rb and "add_component" in self.tools_allowed:
            self.tools_allowed.remove("add_component")

    @property
    def excluded_paths(self):
        from orchestrator import spawn
        return spawn.excluded_paths(self.gs, self.agent["id"])

    def guard_read(self, path: str):
        from orchestrator import trace
        tr = trace.current()
        return tr.guard_read(self.agent["id"], path) if tr else None

    def remember(self, note: str) -> str:
        from orchestrator import trace
        tr = trace.current()
        if not note.strip() or tr is None:
            return "Nothing to remember."
        tr.remember(self.agent["id"], note)
        return "Noted in your private memory."

    def spawn_subtask(self, data) -> str:
        from orchestrator import spawn
        try:
            child = spawn.spawn_child(self.rt, self.gs, self.agent["id"], str(data.get("title") or "sub-task"),
                                      str(data.get("task") or ""), list(data.get("paths") or []))
        except spawn.SpawnRefused as e:
            return f"Refused to run spawn_subtask: {e}"
        events.emit("spawned", self.agent["id"], child=child["id"], task=child["task"][:200])
        return (f"Spawned sub-agent '{child['id']}' owning {', '.join(child['owned_paths'])}. It runs independently; "
                "do not write in those paths. Continue with your own files.")

    @property
    def _stop_requested(self) -> bool:
        return bool(self.rt.stop())

    def log_terminal(self, msg, tag="info"):
        self.rt.ui.log_terminal(f"[{self.agent['id']}] {msg}", tag)

    def log_tool_call(self, tool, detail):
        try:
            self.rt.ui.log_tool_call(tool, f"[{self.agent['id']}] {detail}")
        except Exception:
            pass

    def _show_diff(self, path):
        pass

    def refresh_file_tree(self):
        try:
            self.rt.ui.refresh_file_tree()
        except Exception:
            pass

    def record_change(self, path, before, after):
        self.written.append(os.path.relpath(path, self.current_workspace_path).replace(os.sep, "/"))
        rec = getattr(self.rt.ui, "record_change", None)
        if rec:
            rec(path, before, after)

    def file_contract_change(self, data) -> str:
        contract = str(data.get("contract") or "").strip()
        reason, proposal = str(data.get("reason") or "").strip(), str(data.get("proposal") or "").strip()
        if not contract or not reason or not proposal:
            return 'Tool error: contract_change needs "contract", "reason" and "proposal".'
        ccr = self.gs.add_ccr(self.agent["id"], contract, reason, proposal)
        return (f"Filed {ccr['id']} with the PM. Keep working against the CURRENT contract; you will be "
                "told the decision in your messages. Do not edit contracts/ yourself.")


# ── context pack ───────────────────────────────────────────────────────────────────

def _tree(wt: Path, owned, limit: int = 50) -> str:
    rows = []
    for o in owned:
        base = Path(wt) / o
        if base.is_file():
            rows.append(f"  {o} ({base.stat().st_size} bytes)")
        elif base.is_dir():
            for root, dirs, files in os.walk(base):
                dirs[:] = [d for d in sorted(dirs) if d not in ("node_modules", "__pycache__", ".git", "dist")]
                for f in sorted(files):
                    p = Path(root) / f
                    rows.append(f"  {p.relative_to(wt).as_posix()} ({p.stat().st_size} bytes)")
                    if len(rows) >= limit:
                        return "\n".join(rows) + "\n  ... (more files)"
    return "\n".join(rows) or "  (nothing written yet)"


def _cap(text: str, n: int) -> str:
    text = text or ""
    if len(text) <= n:
        return text
    half = n // 2
    return f"{text[:half]}\n... [{len(text)} chars, middle trimmed] ...\n{text[-half:]}"


def tool_reminder(actx: AgentContext) -> str:
    lines = ["--- REPLY FORMAT (this overrides anything above) ---",
             "Reply with ONE raw JSON object and NOTHING else. Start with { and end with }.",
             "No prose, no code fences. One tool per reply. Paths are relative to the project root."]
    lines += ["  " + TOOL_FORMATS[t] for t in actx.tools_allowed if t in TOOL_FORMATS]
    return "\n".join(lines)


def context_pack(rt, gs, agent: dict, actx: AgentContext, mode: str, evidence: str) -> str:
    """Everything this agent needs for its next action and nothing else (never other agents' history)."""
    wt = Path(actx.current_workspace_path)
    from orchestrator import spawn, trace
    parts = [library.role_prompt(agent["role"])]
    tr = trace.current()
    sp = tr.spawn_path(agent["id"]) if tr else None
    parts.append("=== SPAWN PROMPT (your starting context) ===\n" + (
        sp.read_text(encoding="utf-8") if sp and sp.is_file() else spawn.build_spawn_prompt(rt, gs, agent, wt)))
    mem = tr.memory(agent["id"])[-900:] if tr else ""
    if mem.strip():
        parts.append("=== YOUR MEMORY ===\n" + mem)
    hands = [gs.agent(d)["handoff"] for d in gs.deps(agent["id"]) if gs.agent(d).get("handoff")]
    hands = [h for h in hands if h["from"] != "architect"]
    if hands:
        parts.append("=== HANDOFFS FROM THE AGENTS YOU DEPEND ON ===\n" + "\n".join(handoff.for_prompt(h) for h in hands))
    notes = wt / "PROJECT_NOTES.md"
    if notes.is_file():
        parts.append("=== PROJECT NOTES (latest) ===\n" + notes.read_text(encoding="utf-8")[-700:])
    if agent["role"] == "frontend":
        skill = design_skill.skill_text()
        if skill:
            parts.append("=== DESIGN PLAYBOOK (follow it) ===\n" + _cap(skill, 3500))
        if actx.design_ctx.get("use_rb"):
            import reactbits
            parts.append("=== REACT BITS (optional, install with add_component; never hand-write them) ===\n"
                         + reactbits.planner_summary([i for i in reactbits.ids()
                                                      if i not in settings.get().disabled_components()])[:1500])
    parts.append("=== YOUR FILES ===\n" + _tree(wt, agent["owned_paths"]))
    if agent.get("summary"):
        parts.append("=== YOUR PROGRESS SO FAR ===\n" + agent["summary"][-600:])
    if agent.get("inbox"):
        parts.append("=== MESSAGES FOR YOU (act on them) ===\n" + "\n".join(
            f"- from {m['from']}: {m['text']}" for m in agent["inbox"][-4:]))
    if mode == "mock":
        waiting = ", ".join(gs.soft_pending(agent["id"]))
        parts.append(f"=== MODE ===\nThe {waiting} agent has not finished yet. Build against the CONTRACT "
                     "(it is exact). Your work will be checked against a mock now and against the real "
                     "service later, so follow the contract to the letter.")
    if evidence:
        parts.append("=== VALIDATION FAILED: FIX EXACTLY THIS ===\n" + _cap(evidence, 2400) +
                     "\nFix the cause in your own files, then call step_done. Do not rewrite files that are fine.")
    return "\n\n".join(p for p in parts if p)


# ── generation ───────────────────────────────────────────────────────────────────────

def _model_role(agent: dict) -> str:
    if agent["kind"] == "review":
        return "review"
    return "cloud" if (agent["model_role"] == "cloud" or agent.get("escalated")) else "local"


def trace_side(model_role: str) -> str:
    return "brain" if model_role in ("cloud", "review") else "hands"


def run_coder(rt, gs, agent: dict, actx: AgentContext, mode: str, evidence: str) -> dict:
    """The tool loop for one generation pass. Returns {"ok", "message", "reason"}."""
    aid = agent["id"]
    role = ROLE_FOR[_model_role(agent)]
    priority = PRIO_ESCALATION if agent.get("escalated") else (PRIO_FIX if evidence else PRIO_NORMAL)
    history, last = [], "Begin. Decide your first action."
    calls = failures = free = 0
    while True:
        if rt.stop():
            raise RunStopped("stopped by user")
        _gate(rt, gs, agent)
        if calls >= ATTEMPT_TOOL_CAP:
            return {"ok": False, "message": "", "reason": f"{ATTEMPT_TOOL_CAP} tool calls without calling step_done"}
        prompt = (context_pack(rt, gs, agent, actx, mode, evidence) + "\n\n"
                  + "\n".join(history[-MAX_HISTORY_TURNS * 2:])
                  + f"\nLast result: {_cap(last, MAX_RESULT_CHARS)}\n\n{tool_reminder(actx)}\nYour next action:")
        gs.update(aid, queued="")
        data = call_model(rt, _model_role(agent), prompt, aid, priority)
        if "error" in data:
            raise ModelFailed(data)
        gs.update(aid, tokens=agent["tokens"] + int(data.get("eval_count") or 0)
                  + int(data.get("prompt_eval_count") or 0))
        response = (data.get("response") or "").strip()
        side = trace_side(_model_role(agent))
        pre = response.split("{", 1)[0].replace("```json", "").replace("```", "").strip()
        if len(pre) > 3 and "{" in response:
            events.emit("narration", aid, text=pre[:600], side=side)
        clean = response.replace("```json", "").replace("```", "").strip()
        if "</think>" in clean:
            clean = clean.split("</think>")[-1].strip()
        a, b = clean.find("{"), clean.rfind("}")
        clean = clean[a:b + 1] if a != -1 and b > a else ""
        tdata = tools.parse_tool_call(clean) if clean else {}
        name = str((tdata or {}).get("tool") or "")
        if not name:
            free += 1
            last = ("PROTOCOL ERROR: your reply contained no tool call. Reply with ONE raw JSON object, "
                    'for example {"tool":"read_file","path":"contracts/openapi.json"}.')
            if free > MAX_FREE_RETRIES:
                return {"ok": False, "message": "", "reason": "the model kept replying without a tool call"}
            continue
        calls += 1
        rt.budget.add_step(aid)
        t0 = time.time()
        bus.tool_start(role, name, {"agent": aid}, raw=clean)
        result = tools.execute_tool(clean, actx)
        ok = not result.startswith(_FAIL_PREFIXES)
        targs = {k: (v if len(str(v)) <= 120 else str(v)[:120] + "...") for k, v in tdata.items() if k != "tool"}
        bus.tool_call(role, name, dict(targs, agent=aid), result, (time.time() - t0) * 1000, ok, raw=clean)
        extra = {}
        if name == "write_file":
            body = str(tdata.get("content") or tdata.get("code") or tdata.get("text") or "")
            extra = {"lines": (body.count("\n") + 1) if body else 0, "preview": body[:1800]}
        elif name == "run_command":
            extra = {"command": str(tdata.get("command") or tdata.get("cmd") or "")[:400], "output": result[:1800]}
        events.emit("tool", aid, name=name, ok=ok, target=str(targs.get("path") or targs.get("command") or "")[:120],
                    result=result[:160], side="hands" if side == "hands" else "brain", **extra)
        gs.update(aid, steps=agent["steps"] + 1, progress=min(0.85, 0.1 + 0.05 * calls),
                  detail=f"{name} {str(targs.get('path') or targs.get('command') or '')[:60]}")
        history += [f"You: {_cap(clean, MAX_TURN_CHARS)}", f"Result: {_cap(result, MAX_TURN_CHARS)}"]
        if result == "STEP_DONE":
            return {"ok": True, "message": str(tdata.get("message") or ""), "reason": ""}
        last = result
        failures = 0 if ok else failures + 1
        if failures >= ATTEMPT_FAIL_AFTER:
            return {"ok": False, "message": "", "reason": f"{failures} failed tool calls in a row. Last: {result[:300]}"}


def run_structured(rt, gs, agent: dict, wt: Path, evidence: str) -> dict:
    """One JSON call that returns whole files (the Architect). Small, cloud, no tool loop."""
    aid = agent["id"]
    _gate(rt, gs, agent)
    spec = rt.spec
    tpl = library.template(spec["project_type"])
    need = [c for c in gs.graph["contracts"]]
    parts = [library.role_prompt(agent["role"]),
             "=== SPEC ===\n" + spec_digest(spec),
             "=== FILES YOU MUST RETURN ===\n" + "\n".join(f"- {c}" for c in need),
             "=== QUALITY CHECKLIST for this project type ===\n" + "\n".join(f"- {q}" for q in tpl.get("quality_checklist", []))]
    owners = "\n".join(f"- {a['id']} ({a['role']}): owns {', '.join(a['owned_paths']) or '-'}; validators {', '.join(a['validators']) or '-'}"
                       for a in gs.agents.values() if a["id"] != aid)
    parts.append("=== THE TEAM THAT WILL BUILD AGAINST YOUR CONTRACTS ===\n" + owners)
    if agent.get("inbox"):
        parts.append("=== MESSAGES ===\n" + "\n".join(f"- from {m['from']}: {m['text']}" for m in agent["inbox"][-4:]))
    if evidence:
        cur = []
        for c in need:
            p = wt / c
            if p.is_file():
                cur.append(f"--- {c} ---\n{_cap(p.read_text(encoding='utf-8'), 2600)}")
        parts.append("=== YOUR CURRENT FILES ===\n" + "\n".join(cur))
        parts.append("=== FIX THIS (then return ALL files again, complete) ===\n" + _cap(evidence, 2400))
    parts.append('Reply with ONE raw JSON object and nothing else:\n'
                 '{"files": [{"path": "contracts/openapi.json", "content": { ...the JSON document itself... }}, ...], '
                 '"notes": "<decisions other agents must know, <= 80 words>"}')

    def parse(d):
        files = d.get("files")
        if not isinstance(files, list) or not files:
            raise schemas.SchemaError('"files" must be a non-empty array of {"path", "content"}')
        out = []
        for i, f in enumerate(files):
            if not isinstance(f, dict) or not f.get("path") or "content" not in f:
                raise schemas.SchemaError(f"files[{i}] needs path and content")
            rel = schemas.norm_path(f["path"])
            if not schemas.owns(agent["owned_paths"], rel):
                raise schemas.SchemaError(f"files[{i}].path '{rel}' is outside {agent['owned_paths']}")
            content = f["content"]
            text = content if isinstance(content, str) else json.dumps(content, indent=2, ensure_ascii=False)
            if rel.endswith(".json"):
                try:
                    json.loads(text)
                except ValueError as e:
                    raise schemas.SchemaError(f"files[{i}] ({rel}) is not valid JSON: {e}")
            out.append((rel, text))
        missing = [c for c in need if c not in [r for r, _ in out]]
        if missing:
            raise schemas.SchemaError(f"missing required file(s): {missing}")
        return out, str(d.get("notes") or "")

    files, notes = ask_json(rt, _model_role(agent), "\n\n".join(parts), parse, agent=aid,
                            priority=PRIO_FIX if evidence else PRIO_NORMAL)
    rt.budget.add_step(aid)
    for rel, text in files:
        p = wt / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text if text.endswith("\n") else text + "\n", encoding="utf-8")
    events.emit("tool", aid, name="write_files", ok=True, target=", ".join(r for r, _ in files)[:160], result="")
    return {"ok": True, "message": notes, "reason": ""}


def run_review(rt, gs, agent: dict) -> dict:
    """One cloud call over a trimmed diff of everything merged so far. Findings are advisory unless high."""
    from orchestrator.worktrees import git
    _, stat = git(rt.repo.root, "diff", "--stat", "baseline", rt.repo.base, check=False)
    _, diff = git(rt.repo.root, "diff", "baseline", rt.repo.base, "--", ".", ":(exclude)contracts", check=False)
    prompt = "\n\n".join([library.role_prompt("reviewer"), "=== SPEC ===\n" + spec_digest(rt.spec, 1400),
                          "=== FILES CHANGED ===\n" + stat[-1500:], "=== DIFF (trimmed) ===\n" + _cap(diff, 7000),
                          'Reply with ONE raw JSON object: {"findings": [{"severity": "high|medium|low", "file": "...", '
                          '"issue": "...", "fix": "..."}], "summary": "<= 60 words"}'])

    def parse(d):
        out = []
        for f in d.get("findings") or []:
            if isinstance(f, dict) and f.get("issue"):
                sev = str(f.get("severity") or "low").lower()
                out.append({"severity": sev if sev in ("high", "medium", "low") else "low",
                            "file": str(f.get("file") or ""), "issue": str(f["issue"])[:400],
                            "fix": str(f.get("fix") or "")[:400]})
        return out, str(d.get("summary") or "")

    findings, summary = ask_json(rt, "review", prompt, parse, agent=agent["id"])
    rt.budget.add_step(agent["id"])
    return {"findings": findings, "summary": summary}


# ── validation ─────────────────────────────────────────────────────────────────────────

def validate(rt, gs, agent: dict, wt: Path, mode: str) -> list:
    """Ownership check, then the agent's validators in order (stop at the first failure)."""
    aid = agent["id"]
    reports = []
    changed = rt.repo.changed_vs_base(wt)
    stray = [p for p in changed if not schemas.owns(agent["owned_paths"], p)]
    if stray and agent["kind"] != "validator":
        rt.repo.revert_paths(wt, stray)
        reports.append(schemas.make_report(
            "ownership", aid, False, mode,
            checks=[{"name": p, "ok": False, "detail": "changed outside your owned paths; reverted"} for p in stray[:20]],
            evidence="You changed files you do not own (they were reverted): " + ", ".join(stray[:20]),
            suggested_fixes=[f"Only change files inside {', '.join(agent['owned_paths'])}; do not run commands "
                             "that write elsewhere"]))
        changed = [p for p in changed if p not in stray]
    for vid in agent["validators"]:
        if reports and not reports[-1]["passed"]:
            break
        if rt.stop():
            raise RunStopped("stopped by user")
        gs.update(aid, detail=f"validating: {vid}" + (" (mock)" if mode == "mock" else ""))
        events.emit("validation_start", aid, validator=vid, mode=mode)
        rep = validators.run(vid, VCtx(agent=agent, root=wt, mode=mode, stop=rt.stop, changed=changed,
                                       graph_contracts=gs.graph["contracts"],
                                       reports_dir=Path(rt.state_dir) / "reports"))
        if rep.get("skipped") in ("playwright not installed", "browser not available") \
                and not settings.get().orchestration().get("require_browser", True):
            rep["passed"] = True                       # explicitly allowed in Settings; recorded as skipped
        reports.append(rep)
    with gs.lock:
        gs.report_seq += 1
        n = gs.report_seq
    d = Path(rt.state_dir) / "reports"
    d.mkdir(parents=True, exist_ok=True)
    for rep in reports:
        (d / f"{n:03d}.{aid}.{rep['validator']}.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
        events.emit("validation", aid, validator=rep["validator"], passed=rep["passed"], mode=rep.get("mode"),
                    line=validators.summary_line(rep), failed=[c.get("name", "") for c in rep.get("checks") or []
                                                               if not c.get("ok")][:8])
    gs.update(aid, last_reports=reports)
    return reports


# ── integrate ──────────────────────────────────────────────────────────────────────────────

def integrate(rt, gs, agent: dict, wt: Path, reports: list, message: str) -> bool:
    aid, repo = agent["id"], rt.repo
    if agent["role"] == "architect":
        v = contracts.bump_version(wt / "contracts")
    else:
        v = None
    changed = repo.changed_vs_base(wt)
    repo.commit_all(wt, f"{aid}: {agent['task'][:70]}")
    if changed:
        ok, conflicts = repo.merge_to_base(aid, f"Merge {aid} ({agent['role']})")
        if not ok:
            gs.fail(aid, "merge_conflict", "merge conflict in: " + ", ".join(conflicts), conflicts=conflicts)
            events.emit("merge", aid, ok=False, conflicts=conflicts)
            return False
        tag = repo.checkpoint(aid)
        if v is not None:
            repo.tag(f"contract-v{v}")
    else:
        tag = ""
    h = handoff.build(agent, gs.dependants(aid), changed, reports, message, repo.root / "contracts")
    handoff.save(rt.state_dir, h)
    with gs.lock:
        gs.merges.append({"agent": aid, "tag": tag, "files": len(changed), "t": time.time()})
        agent["summary"] = (agent.get("summary", "") + f"\nValidated and merged ({tag or 'no file changes'}).").strip()
    events.emit("handoff", aid, to=h["to"], summary=h["summary"][:300], files=len(changed))
    events.emit("merge", aid, ok=True, tag=tag, files=len(changed), contract_version=v)
    gs.set_state(aid, "done", f"validated and merged ({tag})" if tag else "validated", handoff=h, merged=True,
                 evidence="", failure=None, inbox=[])
    return True


# ── the agent's main routine (one thread per agent) ─────────────────────────────────────────

def run_agent(rt, gs, aid: str) -> None:
    try:
        _run(rt, gs, aid)
    except AgentStopped:
        gs.set_state(aid, "dropped", "stopped by the user")
    except (RunStopped, Cancelled):
        gs.set_state(aid, "ready", "stopped")                # resumable
    except ModelFailed as e:
        gs.fail(aid, "llm", str(e), data=e.data)
    except GitError as e:
        gs.fail(aid, "crash", f"git: {e}")
    except Exception as e:                                   # never die silently
        import traceback
        gs.fail(aid, "crash", f"{type(e).__name__}: {e}", trace=traceback.format_exc()[-1500:])


def _run(rt, gs, aid: str) -> None:
    agent, repo = gs.agent(aid), rt.repo
    phase = agent.get("phase") or "work"
    role = ROLE_FOR[_model_role(agent)]
    wt = repo.wt_path(aid)
    if phase == "rebind" and wt.exists() and not agent.get("fresh_wt"):
        ok, conflicts = repo.merge_base_into(wt)             # bring in what the dependency merged
        if not ok:
            gs.fail(aid, "merge_conflict", "merge conflict in: " + ", ".join(conflicts), conflicts=conflicts)
            return
    elif not (phase == "fix" and wt.exists() and not agent.get("fresh_wt")):
        wt = repo.add_worktree(aid)
    mode = "mock" if gs.soft_pending(aid) else "real"
    bus.agent_step(role, aid, f"{aid}: {agent['task'][:70]}" + (" (fix)" if phase == "fix" else ""))
    gs.set_state(aid, "running", "starting" if phase == "work" else phase, mode=mode, branch=repo.branch(aid),
                 fresh_wt=False)
    evidence = agent.get("evidence") or ""
    kind = agent["kind"]
    try:
        import llm as _llm
        r = _llm.resolve_role(ROLE_FOR[_model_role(agent)])
        gs.update(aid, model_label=f"{r['provider']}/{r['model']}")
    except Exception:
        pass
    if phase == "work":
        from orchestrator import spawn
        text = spawn.write_spawn_prompt(rt, gs, agent, wt)
        events.emit("spawn", aid, workspace=str(wt), prompt=text[:6000],
                    spawned_by=agent.get("parent") or "main")

    if kind == "review":
        out = run_review(rt, gs, agent)
        high = [f for f in out["findings"] if f["severity"] == "high"]
        gs.update(aid, findings=out["findings"], summary=out["summary"])
        events.emit("review", aid, findings=len(out["findings"]), high=len(high), summary=out["summary"][:300])
        if high and not agent.get("evidence"):
            gs.fail(aid, "review", "; ".join(f"{f['file']}: {f['issue']}" for f in high)[:600], findings=high)
            return
        gs.set_state(aid, "done", f"{len(out['findings'])} finding(s)", merged=True)
        return

    need_gen = kind in ("coder", "structured") and not (phase == "rebind" and not evidence)
    actx = AgentContext(rt, gs, agent, wt)
    message = ""
    while True:
        if need_gen:
            if kind == "structured":
                out = run_structured(rt, gs, agent, wt, evidence)
            else:
                out = run_coder(rt, gs, agent, actx, mode, evidence)
            message = out["message"] or message
            with gs.lock:
                wrote = sorted(set(actx.written))[-12:]
                agent["summary"] = (f"Files you wrote: {', '.join(wrote) or 'none'}."
                                    + (f" Your last note: {out['message'][:200]}" if out["message"] else "")
                                    + (f" Last pass ended early: {out['reason'][:200]}" if out["reason"] else ""))
        gs.set_state(aid, "validating", "running validators", progress=0.9)
        reports = validate(rt, gs, agent, wt, mode)
        failed = [r for r in reports if not r["passed"]]
        if not failed:
            break
        ev = validators.evidence_for_agent(reports)
        sig = "|".join(f"{r['validator']}:" + ",".join(c.get("name", "") for c in (r.get("checks") or []) if not c.get("ok"))[:120]
                       for r in failed)
        if kind == "validator":
            gs.fail(aid, "qa", ev[:300], evidence=ev, reports=[{"validator": r["validator"], "failed": [
                {"name": c.get("name", ""), "detail": str(c.get("detail", ""))[:200]} for c in (r.get("checks") or [])
                if not c.get("ok")][:12]} for r in failed], signature=sig)
            return
        n = rt.budget.add_fix_round(aid)
        rt.budget.failure(True)
        gs.update(aid, fix_rounds=n)
        limit = agent["budget"].get("max_fix_rounds", 4) + rt.budget.agents[aid]["bonus"].get("max_fix_rounds", 0)
        if n >= limit:
            gs.fail(aid, "validation", f"validators still failing after {n} rounds", evidence=ev, signature=sig)
            return
        if n == limit - 1 and agent["model_role"] == "local" and not agent.get("escalated"):
            agent["escalated"] = True                         # this round goes to the cloud model
            events.emit("escalation", aid, to="cloud", reason=f"{n} failed rounds on the local model")
            bus.escalation("coder", "planner", f"{aid}: {n} failed validation rounds; next round on the cloud model")
        evidence, need_gen = ev, True
        gs.set_state(aid, "running", f"fixing (round {n})" + (" on the cloud model" if agent.get("escalated") else ""),
                     phase="fix", evidence=ev)
    rt.budget.failure(False)
    if mode == "mock":
        repo.commit_all(wt, f"{aid}: work validated against the contract mock")
        waiting = ", ".join(gs.soft_pending(aid)) or "dependency"
        gs.set_state(aid, "blocked", f"waiting for {waiting} handoff (validated against the mock)",
                     phase="rebind", evidence="", progress=0.7)
        return
    integrate(rt, gs, agent, wt, reports, message)
