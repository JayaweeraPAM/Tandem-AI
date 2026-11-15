"""End-to-end proof of the multi-agent orchestrator on the notes-app scenario.

REAL: the pipeline, schemas, scheduler, budgets, git worktrees/merges/tags, tool layer with
      ownership enforcement, the validator runner (a live server hit on every endpoint, a real
      Chromium browser), handoffs, PM routing, resume from disk, process cleanup.
SCRIPTED: the model replies (this machine has no Ollama and no cloud key). The script injects
      real defects so the fix loops are exercised:
        - the Architect's first contract set misses a check for one route
        - the Backend first tries to write outside its folder, then ships a wrong status code
        - the Frontend ships a call to an endpoint that is not in the contract

Run: python tests/test_orch_e2e.py            (all scenarios)
     python tests/test_orch_e2e.py --real     (use your configured models instead of the script)
"""
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

REAL = "--real" in sys.argv
if not REAL:
    tmp = tempfile.mkdtemp()
    os.environ["APPDATA"] = tmp
    os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import llm  # noqa: E402
import settings  # noqa: E402
from orchestrator import events, procs  # noqa: E402
from orchestrator.runner import HeadlessUI, Pipeline, can_resume  # noqa: E402
from orchestrator.worktrees import git  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "notes_app"
REQUEST = "A small notes app: users can sign up, log in, and create, list, and delete notes. Web UI + REST API."


def fx(rel):
    return (FIX / rel).read_text(encoding="utf-8")


SPEC = {
    "goal": "A small notes web app with accounts: sign up, log in, create, list and delete notes.",
    "users": ["individual users keeping personal notes"], "project_type": "web_app",
    "features": {"must": ["sign up with email and password", "log in", "create a note", "list my notes",
                          "delete a note"], "should": ["log out"], "could": []},
    "non_functional": ["passwords are stored hashed", "responsive at 390px", "no console errors"],
    "stack": {"backend": "Python standard library HTTP server, in-memory storage",
              "frontend": "plain HTML, CSS and JavaScript (no build step)", "database": "in-memory"},
    "acceptance_criteria": [
        {"id": "AC1", "text": "A new user can sign up", "check": "api", "how": "POST /signup returns 201"},
        {"id": "AC2", "text": "A user can log in and gets a token", "check": "api", "how": "POST /login returns 200"},
        {"id": "AC3", "text": "A logged-in user can create, list and delete notes", "check": "api", "how": "notes routes"},
        {"id": "AC4", "text": "The whole flow works in the browser", "check": "ui", "how": "ui flow"},
        {"id": "AC5", "text": "The UI is pleasant to use", "check": "manual", "how": ""}],
    "assumptions": ["Notes are private to their owner", "Data does not need to survive a restart"],
    "open_questions": [{"question": "Should notes support rich text?", "blocking": False, "default": "plain text only"}]}
CRITIQUE = {"missing": ["no rule for duplicate sign-ups"], "risky": ["auth on every notes route"], "contradictory": [],
            "spec_patches": {"add_must": [], "add_non_functional": ["duplicate email is rejected"],
                             "add_assumptions": [], "add_acceptance_criteria": []}}
GRAPH = {"project_type": "web_app",
         "agents": [
             {"id": "architect", "role": "architect", "responsibilities": ["Write the API, UI and runtime contracts"]},
             {"id": "backend", "role": "backend", "validators": ["files", "http_api"],
              "responsibilities": ["Implement every operation in contracts/openapi.json"], "outputs": ["backend/server.py"]},
             {"id": "frontend", "role": "frontend", "validators": ["files", "ui_smoke"],
              "responsibilities": ["Build the UI against the contract"]},
             {"id": "qa", "role": "qa", "responsibilities": ["Run API checks and UI flows on the merged result"]}],
         "edges": [{"from": "backend", "to": "frontend", "kind": "soft", "handoff_artifact": "running API facts"},
                   {"from": "backend", "to": "qa", "kind": "hard"}, {"from": "frontend", "to": "qa", "kind": "hard"}],
         "contracts": ["contracts/openapi.json", "contracts/api_checks.json", "contracts/ui_checks.json",
                       "contracts/runtime.json"],
         "parallel_groups": [["backend", "frontend"]], "reasons": []}


def tool(**kw):
    return json.dumps(kw)


class Script:
    """Scripted model. Keeps per-agent position; reacts to 'VALIDATION FAILED' in the prompt."""

    def __init__(self, backend_bad_rounds=1, enhancer_error=False, frontend_defect=True, architect_defect=True):
        self.lock = threading.Lock()
        self.calls = []                     # (role, agent)
        self.pos = {}
        self.active_local, self.max_local = 0, 0
        self.backend_bad_rounds, self.backend_fails = backend_bad_rounds, 0
        self.enhancer_error = enhancer_error
        self.frontend_defect, self.architect_defect = frontend_defect, architect_defect
        self.prompts = {}

    def __call__(self, role, prompt, notify=None, stop=None, agent=""):
        with self.lock:
            self.calls.append((role, agent))
            self.prompts.setdefault(agent, []).append(prompt)
            if role == "coder":
                self.active_local += 1
                self.max_local = max(self.max_local, self.active_local)
        try:
            if role == "coder":
                time.sleep(0.12)            # long enough for the two local agents to overlap
            text = self.reply(role, prompt, agent)
        finally:
            if role == "coder":
                with self.lock:
                    self.active_local -= 1
        if isinstance(text, dict):
            return text
        return {"response": text, "eval_count": max(1, len(text) // 4), "prompt_eval_count": len(prompt) // 4,
                "provider": "scripted", "model": "scripted", "latency_ms": 5}

    def step(self, agent):
        with self.lock:
            self.pos[agent] = self.pos.get(agent, 0) + 1
            return self.pos[agent]

    def reply(self, role, prompt, agent):
        fixing = "=== VALIDATION FAILED: FIX EXACTLY THIS ===" in prompt or "=== FIX THIS (then" in prompt
        if agent == "enhancer":
            if self.enhancer_error:
                return {"error": "[OpenRouter] payment (HTTP 402): Insufficient credits", "kind": "payment",
                        "error_card": {"role": "planner", "provider": "openrouter", "model": "m", "kind": "payment",
                                       "status": 402, "message": "Insufficient credits", "attempts": 1, "tried": [],
                                       "hint": "402 = usage limit or billing required"}}
            return json.dumps(SPEC)
        if agent == "analyst":
            return json.dumps(CRITIQUE if "=== TASK: CRITIQUE ===" in prompt else GRAPH)
        if agent == "architect":
            checks = json.loads(fx("contracts/api_checks.json"))
            if self.architect_defect and not fixing:
                checks["checks"] = [c for c in checks["checks"] if c["method"] != "DELETE"]     # misses a route
            return json.dumps({"files": [
                {"path": "contracts/openapi.json", "content": json.loads(fx("contracts/openapi.json"))},
                {"path": "contracts/api_checks.json", "content": checks},
                {"path": "contracts/ui_checks.json", "content": json.loads(fx("contracts/ui_checks.json"))},
                {"path": "contracts/runtime.json", "content": json.loads(fx("contracts/runtime.json"))}],
                "notes": "Backend serves ../frontend at / so UI and API share one origin. Tokens are bearer tokens."})
        if agent == "backend":
            n = self.step(agent)
            good = fx("backend/server.py")
            bad = good.replace("return self.send_json(204)", 'return self.send_json(200, {"error": "deleted"})')
            if n == 1:
                return tool(tool="write_file", path="frontend/hack.js", content="// not mine")     # ownership violation
            if "Last result: Written ->" in prompt:
                return tool(tool="step_done", message="Implemented all six operations with the standard library; "
                                                      "passwords are salted and hashed.")
            if fixing:
                with self.lock:
                    self.backend_fails += 1
                    still_bad = self.backend_fails < self.backend_bad_rounds
                return tool(tool="write_file", path="backend/server.py", content=bad if still_bad else good)
            return tool(tool="write_file", path="backend/server.py", content=bad if self.backend_bad_rounds else good)
        if agent == "frontend":
            n = self.step(agent)
            js = fx("frontend/app.js")
            if fixing:
                if "Last result: Written ->" in prompt:
                    return tool(tool="step_done", message="Fixed the notes call to match the contract.")
                return tool(tool="write_file", path="frontend/app.js", content=js)
            if n == 1:
                return tool(tool="write_file", path="frontend/index.html", content=fx("frontend/index.html"))
            if n == 2:
                return tool(tool="write_file", path="frontend/style.css", content=fx("frontend/style.css"))
            if n == 3:
                bad_js = js.replace("api('GET', '/notes')", "api('GET', '/api/v2/notes')") if self.frontend_defect else js
                return tool(tool="write_file", path="frontend/app.js", content=bad_js)
            return tool(tool="step_done", message="Built the notes UI with every selector from the UI contract.")
        if agent == "pm":
            if "=== TASK: FINAL DONE-CHECK ===" in prompt:
                return json.dumps({"done": True, "summary": "All API checks and the UI flow pass on the merged result.",
                                   "criteria": [{"id": "AC1", "status": "verified", "evidence": "signup check"},
                                                {"id": "AC2", "status": "verified", "evidence": "login check"},
                                                {"id": "AC3", "status": "verified", "evidence": "notes checks"},
                                                {"id": "AC4", "status": "verified", "evidence": "ui flow"},
                                                {"id": "AC5", "status": "unverified", "evidence": "manual"}],
                                   "follow_ups": ["Persist data to disk"]})
            return json.dumps({"ops": [{"op": "stop", "reason": "scripted PM has no plan for this"}], "note": "n"})
        return json.dumps({"error": f"no script for {agent}"})


class UI(HeadlessUI):
    def __init__(self, answers=None, stop_after_merge=None):
        self.logs, self.asked, self.errors, self.stages = [], [], [], []
        self.answers = dict(answers or {})
        self.stop_after_merge = stop_after_merge
        self.spec_seen = self.graph_seen = None

    def log_terminal(self, msg, tag="info"):
        self.logs.append((tag, msg))

    def show_llm_error(self, data):
        self.errors.append(data)

    def ask_user(self, title, message, buttons):
        self.asked.append((title, message, list(buttons)))
        return self.answers.get(title, buttons[-1])

    def approve_spec(self, spec, auto=False):
        self.spec_seen = spec
        return spec

    def approve_graph(self, graph, critique, auto=False):
        self.graph_seen = graph
        return graph

    def orch_stage(self, stage, detail=""):
        self.stages.append(stage)


def configure():
    S = settings.get()
    S.set_provider("openrouter", enabled=True)
    S.set_role("planner", provider="openrouter", model="scripted-cloud")
    S.set_role("coder", provider="ollama", model="scripted-local")
    S.data["safety"] = {"max_steps": 200, "max_planner_calls": 60, "max_runtime_min": 30,
                        "max_consecutive_failures": 12}


def tags(root):
    return [t for t in git(root, "tag", "--list", "--sort=creatordate")[1].splitlines() if t.strip()]


def run_scenario(name, script, ui, root=None, resume=False):
    seen = []
    events.subscribe(seen.append)
    llm.call_role = script
    root = root or Path(tempfile.mkdtemp()) / "notes-build"
    t0 = time.time()
    p = Pipeline(ui, root)
    res = p.resume() if resume else p.run(REQUEST)
    events.unsubscribe(seen.append)
    print(f"  [{name}] {res['status']} in {time.time() - t0:.0f}s - {res['detail'][:110]}")
    return p, res, seen, root


def scenario_full():
    print("scenario 1: full run with injected defects")
    s, ui = Script(), UI()
    p, res, ev, root = run_scenario("full", s, ui)
    if res["status"] != "done":
        for tag, m in ui.logs[-25:]:
            print("   ", tag, m[:300])
        print(json.dumps(p.gs.snapshot()["agents"], indent=1)[:3000] if p.gs else "")
    assert res["status"] == "done", res
    gs = p.gs
    # pipeline stages, spec and graph
    assert ui.stages[:3] == ["enhance", "analyze", "execute"] and ui.stages[-2:] == ["final", "done"], ui.stages
    assert ui.spec_seen["project_type"] == "web_app" and any("assumed: plain text only" in a for a in ui.spec_seen["assumptions"])
    assert [a["id"] for a in ui.graph_seen["agents"]] == ["architect", "backend", "frontend", "qa"]
    assert "duplicate email is rejected" in json.loads((root / ".tandem/spec.json").read_text())["non_functional"]
    assert all(a["state"] == "done" for a in gs.agents.values()), {a["id"]: a["state"] for a in gs.agents.values()}

    # architect: first contract set rejected by the contracts validator, fixed in one round
    kinds = [(e["agent"], e.get("validator"), e.get("passed")) for e in ev if e["kind"] == "validation"]
    assert ("architect", "contracts", False) in kinds and ("architect", "contracts", True) in kinds, kinds
    assert (root / "contracts/VERSION").read_text().strip() == "1" and "contract-v1" in tags(root)

    # backend: ownership violation refused in the tool layer; wrong status caught on a LIVE server; fixed
    b_tools = [(e["name"], e["ok"], e["target"]) for e in ev if e["kind"] == "tool" and e["agent"] == "backend"]
    assert b_tools[0] == ("write_file", False, "frontend/hack.js"), b_tools[:2]
    assert not (root / "frontend/hack.js").exists()
    assert ("backend", "http_api", False) in kinds and ("backend", "http_api", True) in kinds
    first_fail = next(e for e in ev if e["kind"] == "validation" and e["agent"] == "backend" and not e["passed"])
    assert "delete note" in first_fail["failed"], first_fail
    assert any("expected 204 got 200" in pr for pr in s.prompts["backend"]), "evidence must reach the agent"
    rep = json.loads(sorted((root / ".tandem/reports").glob("*.backend.http_api.json"))[-1].read_text())
    assert rep["passed"] and len(rep["checks"]) == 15 and rep["commands"][-1]["role"] == "server"

    # frontend: started in parallel against the contract mock, blocked for the handoff, rebound to the real API,
    # where the out-of-contract call was caught and fixed
    fmodes = [(e.get("mode"), e.get("passed")) for e in ev if e["kind"] == "validation" and e["agent"] == "frontend"
              and e.get("validator") == "ui_smoke"]
    assert fmodes[0] == ("mock", True) and ("real", False) in fmodes and fmodes[-1] == ("real", True), fmodes
    states = [(e["agent"], e["state"]) for e in ev if e["kind"] == "agent_state"]
    assert ("frontend", "blocked") in states
    assert states.index(("frontend", "running")) < states.index(("backend", "done")), "frontend must start before backend is done"
    bad = next(e for e in ev if e["kind"] == "validation" and e["agent"] == "frontend" and e.get("mode") == "real"
               and not e["passed"])
    assert any("is in the contract" in f for f in bad["failed"]), bad
    assert any("/api/v2/notes" in pr for pr in s.prompts["frontend"])
    assert "backend" in [h for e in ev if e["kind"] == "handoff" for h in [e["agent"]]]
    ho = json.loads((root / ".tandem/handoffs/backend.json").read_text())
    assert ho["to"] == ["frontend", "qa"] and ho["facts"]["start"] == "python server.py" \
        and ho["validated"][-1]["validator"] == "http_api" and ho["validated"][-1]["passed"]
    assert any("From backend:" in pr for pr in s.prompts["frontend"]), "the handoff must reach the frontend"

    # QA on the merged result: API + UI, real mode
    qa = [(e.get("validator"), e.get("passed"), e.get("mode")) for e in ev if e["kind"] == "validation" and e["agent"] == "qa"]
    assert qa == [("http_api", True, "real"), ("ui_smoke", True, "real")], qa
    assert ("qa", "x") not in s.calls and not [c for c in s.calls if c[1] == "qa"], "QA needs no model call when green"

    # isolation, merges in dependency order, checkpoints, clean base
    ts = tags(root)
    assert [t for t in ts if t.startswith("checkpoint")] == ["checkpoint-01-architect", "checkpoint-02-backend",
                                                             "checkpoint-03-frontend"], ts
    assert (root / "backend/server.py").is_file() and (root / "frontend/app.js").is_file()
    assert "/api/v2/notes" not in (root / "frontend/app.js").read_text() and "send_json(204)" in (root / "backend/server.py").read_text()
    assert git(root, "status", "--porcelain")[1].strip() == "", "base branch must be clean"
    log = git(root, "log", "--oneline", "--merges")[1]
    assert "Merge backend" in log and "Merge frontend" in log and "Merge architect" in log

    # scheduler: both local agents wanted the model; only one call ran at a time; the wait was visible
    assert s.max_local == 1, s.max_local
    assert any(e["kind"] == "queued" and e["reason"] == "waiting for local model" for e in ev)
    roles = {a: {r for r, x in s.calls if x == a} for a in ("enhancer", "analyst", "architect", "backend", "frontend", "pm")}
    assert roles == {"enhancer": {"planner"}, "analyst": {"planner"}, "architect": {"planner"}, "backend": {"coder"},
                     "frontend": {"coder"}, "pm": {"planner"}}, roles

    # context packs stay small and never contain another agent's transcript
    assert max(len(pr) for pr in s.prompts["backend"]) < 16000
    assert not any("data-testid=note-add" in pr and "Last result" in pr and "index.html" in pr.split("Last result")[1]
                   for pr in s.prompts["backend"])

    # final report + budget + no orphans
    report = Path(res["report"]).read_text(encoding="utf-8")
    assert "**Result:** DONE" in report and "| AC5 |" in report and "unverified" in report and "checkpoint-02-backend" in report
    assert "python server.py" in report
    b = res["budget"]
    assert b["cloud_calls"] >= 5 and b["agents"]["backend"]["fix_rounds"] == 1 and b["agents"]["architect"]["fix_rounds"] == 1
    assert procs.alive_count() == 0
    notes = (root / "PROJECT_NOTES.md").read_text()
    assert "Goal:" in notes
    print("  ok: spec -> graph -> contracts -> backend (live server, every endpoint) -> frontend (mock, then real API, "
          "browser) -> QA -> merged -> report")
    return root


def scenario_planner_failure():
    print("scenario 2: Enhancer fails with HTTP 402 -> error card + Retry/Stop, nothing substituted")
    s, ui = Script(enhancer_error=True), UI()
    p, res, ev, root = run_scenario("402", s, ui)
    assert res["status"] == "stopped" and ui.errors and ui.errors[0]["error_card"]["status"] == 402
    assert ui.asked[0][0] == "The Enhancer failed" and ui.asked[0][2] == ["Retry", "Stop"]
    assert not (root / ".tandem/graph.json").exists() and not (root / "backend").exists()
    assert [a for r, a in s.calls] == ["enhancer"], s.calls


def scenario_escalation():
    print("scenario 3: backend keeps failing -> escalated to the cloud model -> then the PM / user")
    s, ui = Script(backend_bad_rounds=99, frontend_defect=False, architect_defect=False), UI(
        answers={"backend failed and the PM could not resolve it": "Stop",
                 "The PM recommends stopping": "Stop"})
    p, res, ev, root = run_scenario("escalation", s, ui)
    assert res["status"] == "stopped", res
    esc = [e for e in ev if e["kind"] == "escalation"]
    assert esc and esc[0]["agent"] == "backend" and esc[0]["to"] == "cloud"
    b_roles = [r for r, a in s.calls if a == "backend"]
    assert "coder" in b_roles and "planner" in b_roles, "the escalated round must use the cloud model"
    assert b_roles.index("planner") > b_roles.index("coder")
    assert any(a == "pm" for r, a in s.calls), "after the escalation fails the PM is asked"
    assert p.gs.agent("backend")["fix_rounds"] == 4 and not (root / "backend").exists(), "a failing branch is never merged"
    assert p.gs.agent("qa")["state"] == "pending"
    assert procs.alive_count() == 0


def scenario_stop_and_resume():
    print("scenario 4: stop mid-run, then resume from disk without redoing finished agents")
    s = Script(frontend_defect=False, architect_defect=False, backend_bad_rounds=0)
    ui = UI()
    stopper = {"armed": True}

    def watch(ev):
        if stopper["armed"] and ev["kind"] == "merge" and ev["agent"] == "architect":
            ui._stop_requested = True                   # the user presses Stop right after the contracts merge
    events.subscribe(watch)
    p, res, ev, root = run_scenario("stop", s, ui)
    events.unsubscribe(watch)
    assert res["status"] == "stopped" and can_resume(root)
    st = json.loads((root / ".tandem/state.json").read_text())["agents"]
    assert st["architect"]["state"] == "done" and st["qa"]["state"] != "done"
    assert procs.alive_count() == 0
    n_arch = sum(1 for r, a in s.calls if a == "architect")
    stopper["armed"] = False
    ui2 = UI()
    p2, res2, ev2, _ = run_scenario("resume", s, ui2, root=root, resume=True)
    assert res2["status"] == "done", res2
    assert sum(1 for r, a in s.calls if a == "architect") == n_arch, "the architect must not run again"
    assert all(a["state"] == "done" for a in p2.gs.agents.values()) and not can_resume(root)
    assert (root / "frontend/index.html").is_file()


if __name__ == "__main__":
    if REAL:
        ui = UI(answers={})
        root = Path(tempfile.mkdtemp()) / "notes-real"
        print("REAL MODELS: planner =", llm.resolve_role("planner")["model"], "| coder =", llm.resolve_role("coder")["model"])
        res = Pipeline(ui, root).run(REQUEST)
        print(json.dumps({k: res[k] for k in ("status", "detail", "report")}, indent=1))
        for tag, m in ui.logs[-40:]:
            print(tag, m[:200])
        sys.exit(0 if res["status"] == "done" else 1)
    configure()
    scenario_full()
    scenario_planner_failure()
    scenario_escalation()
    scenario_stop_and_resume()
    print("orchestrator end-to-end tests passed")
