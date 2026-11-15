"""Orchestrator core: schemas, scheduler, budget, process control, git worktrees.
Run: python tests/test_orch_core.py"""
import json
import os
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from orchestrator import procs, schemas  # noqa: E402
from orchestrator.budget import Budget, RunStopped  # noqa: E402
from orchestrator.scheduler import PRIO_NORMAL, PRIO_PM, Cancelled, Scheduler  # noqa: E402
from orchestrator.schemas import SchemaError  # noqa: E402
from orchestrator.worktrees import Repo, git  # noqa: E402

# ── schemas: EnhancedSpec ───────────────────────────────────────────────────────
SPEC = {"goal": "Notes app", "users": ["anyone"], "project_type": "web_app",
        "features": {"must": ["sign up", "log in", "notes CRUD"], "should": [], "could": []},
        "non_functional": ["passwords hashed"], "stack": {"backend": "python", "frontend": "html"},
        "acceptance_criteria": [{"id": "AC1", "text": "can sign up", "check": "api", "how": "POST /signup 201"},
                                "a plain string criterion"],
        "assumptions": ["single user per browser"],
        "open_questions": [{"question": "dark mode?", "blocking": False, "default": "no"}]}
s = schemas.validate_spec(SPEC)
assert s["acceptance_criteria"][1] == {"id": "AC2", "text": "a plain string criterion", "check": "manual", "how": ""}
for bad, frag in [({**SPEC, "project_type": "game"}, "project_type"),
                  ({**SPEC, "features": {"must": []}}, "features.must"),
                  ({**SPEC, "acceptance_criteria": []}, "acceptance_criteria"),
                  ({**SPEC, "open_questions": [{"question": "q", "blocking": False}]}, "default"),
                  ({**SPEC, "open_questions": [{"question": f"q{i}", "blocking": True} for i in range(4)]}, "at most 3")]:
    try:
        schemas.validate_spec(bad)
        raise SystemExit(f"accepted bad spec: {frag}")
    except SchemaError as e:
        assert frag in str(e), (frag, str(e))
crit = schemas.validate_critique({"missing": ["logout"], "risky": [], "contradictory": [],
                                  "spec_patches": {"add_must": ["log out"], "add_acceptance_criteria": ["can log out"]}})
s2 = schemas.apply_critique(s, crit)
assert "log out" in s2["features"]["must"] and s2["acceptance_criteria"][-1]["text"] == "can log out"

# ── schemas: AgentGraph ──────────────────────────────────────────────────────────
ROLES = {"architect": {"kind": "structured", "model_role": "cloud", "owned_paths": ["contracts/"],
                       "tools_allowed": [], "validators": ["contracts"]},
         "backend": {"kind": "coder", "model_role": "local", "owned_paths": ["backend/"],
                     "tools_allowed": ["write_file", "read_file", "run_command", "step_done"],
                     "validators": ["files", "http_api"]},
         "frontend": {"kind": "coder", "model_role": "local", "owned_paths": ["frontend/"],
                      "tools_allowed": ["write_file", "read_file", "step_done"], "validators": ["files"]},
         "qa": {"kind": "validator", "model_role": "cloud", "owned_paths": ["tests/"], "tools_allowed": [],
                "validators": ["http_api"]}}
VAL = {"files", "contracts", "http_api", "ui_smoke", "build"}
G = {"project_type": "web_app",
     "agents": [{"id": "pm", "role": "pm", "responsibilities": ["x"]},
                {"id": "architect", "role": "architect", "responsibilities": ["write contracts"]},
                {"id": "backend", "role": "backend", "responsibilities": ["api"]},
                {"id": "frontend", "role": "frontend", "responsibilities": ["ui"]},
                {"id": "qa", "role": "qa", "responsibilities": ["e2e"]}],
     "edges": [{"from": "backend", "to": "frontend", "kind": "soft"},
               {"from": "backend", "to": "qa"}, {"from": "frontend", "to": "qa"}],
     "contracts": ["contracts/openapi.json"], "parallel_groups": [["backend", "frontend"]]}
g = schemas.validate_graph(G, ROLES, VAL)
assert [a["id"] for a in g["agents"]] == ["architect", "backend", "frontend", "qa"]        # PM is not a node
be = next(a for a in g["agents"] if a["id"] == "backend")
assert be["model_role"] == "local" and be["validators"] == ["files", "http_api"] and be["kind"] == "coder"
assert be["budget"]["max_fix_rounds"] == 4
edges = {(e["from"], e["to"]): e["kind"] for e in g["edges"]}
assert edges[("architect", "backend")] == "hard" and edges[("architect", "qa")] == "hard"   # contracts first
assert edges[("backend", "frontend")] == "soft"
assert schemas.topo_layers(g) == [["architect"], ["backend"], ["frontend"], ["qa"]]


def bad_graph(mut, frag):
    d = json.loads(json.dumps(G))
    mut(d)
    try:
        schemas.validate_graph(d, ROLES, VAL)
        raise SystemExit(f"accepted bad graph: {frag}")
    except SchemaError as e:
        assert frag in str(e), (frag, str(e))


bad_graph(lambda d: d["agents"].append({"id": "x", "role": "wizard", "responsibilities": ["x"]}), "role library")
bad_graph(lambda d: d["agents"].append({"id": "backend", "role": "backend", "responsibilities": ["x"]}), "duplicate")
bad_graph(lambda d: d["agents"][3].update(owned_paths=["backend/api/"]), "must not overlap")
bad_graph(lambda d: d["agents"][2].update(owned_paths=["contracts/x.json"]), "must not overlap")
bad_graph(lambda d: d["agents"][2].update(validators=["telepathy"]), "unknown validator")
bad_graph(lambda d: d["agents"][2].update(tools_allowed=["browser_action"]), "may not use tool")
bad_graph(lambda d: d["agents"][2].update(owned_paths=["../etc/"]), "relative path")
bad_graph(lambda d: d["edges"].append({"from": "qa", "to": "backend"}), "cycle")
bad_graph(lambda d: d["edges"].append({"from": "ghost", "to": "qa"}), "unknown agent")
assert schemas.owns(["backend/", "README.md"], "backend/app/x.py") and schemas.owns(["README.md"], "README.md")
assert not schemas.owns(["backend/"], "backendx/y.py") and not schemas.owns(["backend/"], "frontend/a.js")
h = schemas.make_handoff("backend", ["frontend"], ["a"], "word " * 300, [])
assert len(h["summary"].split()) <= 202
print("schemas ok")

# ── scheduler: one local model at a time, cloud in parallel, priority order ───────────────
sch = Scheduler(local_limit=1, cloud_limit=3, is_local=lambda p: p in ("ollama", "lmstudio"))
order, waits = [], []
start_gate = threading.Event()


def job(name, pid, prio, hold=0.15):
    def fn():
        order.append(name)
        time.sleep(hold)
    sch.run(pid, prio, name, fn, on_wait=lambda r: waits.append((name, r)))


first = threading.Thread(target=job, args=("first", "ollama", PRIO_NORMAL, 0.4))
first.start()
time.sleep(0.1)
ths = [threading.Thread(target=job, args=("normal-a", "ollama", PRIO_NORMAL)),
       threading.Thread(target=job, args=("normal-b", "lmstudio", PRIO_NORMAL)),      # other local provider: same lane
       threading.Thread(target=job, args=("pm", "ollama", PRIO_PM))]
for t in ths:
    t.start()
    time.sleep(0.03)
cloud = [threading.Thread(target=job, args=(f"cloud{i}", "openrouter", PRIO_NORMAL, 0.3)) for i in range(3)]
t0 = time.time()
for t in cloud:
    t.start()
for t in cloud:
    t.join()
cloud_time = time.time() - t0
first.join()
for t in ths:
    t.join()
local_order = [o for o in order if not o.startswith("cloud")]
assert local_order == ["first", "pm", "normal-a", "normal-b"], local_order          # priority, then FIFO
assert sch.max_seen["local"] == 1 and sch.max_seen["cloud:openrouter"] == 3, sch.max_seen
assert cloud_time < 0.75, cloud_time                                                  # ran concurrently
assert ("normal-a", "waiting for local model") in waits
stop_flag = {"v": False}
blocker = threading.Thread(target=job, args=("blocker", "ollama", PRIO_NORMAL, 0.6))
blocker.start()
time.sleep(0.1)
res = {}


def cancelled():
    try:
        sch.run("ollama", PRIO_NORMAL, "c", lambda: res.setdefault("ran", True), stop=lambda: stop_flag["v"])
    except Cancelled:
        res["cancelled"] = True


ct = threading.Thread(target=cancelled)
ct.start()
time.sleep(0.1)
stop_flag["v"] = True
ct.join()
blocker.join()
assert res == {"cancelled": True} and sch.waiting() == {}
print("scheduler ok")

# ── budget ───────────────────────────────────────────────────────────────────────────
asked = []
answers = ["Continue", "Stop"]
b = Budget({"max_steps": 3, "max_planner_calls": 2, "max_runtime_min": 60, "max_consecutive_failures": 2},
           token_budget=1000, ask=lambda t, m, btns: (asked.append(m), answers.pop(0))[1])
b.register("backend", {"max_steps": 2, "max_model_calls": 5, "max_fix_rounds": 2})
b.gate("backend")
b.add_step("backend")
b.add_step("backend")
assert b.hit("backend")[:2] == ("backend", "max_steps")                # per-agent limit
b.gate("backend")                                                        # Continue -> agent limit doubles
assert not b.hit("backend") and "Continue / Stop" in asked[0]
b.add_step("backend")
assert b.hit("")[:2] == ("run", "max_steps")                           # global limit
try:
    b.gate("backend")
    raise SystemExit("expected RunStopped")
except RunStopped:
    pass
b2 = Budget({"max_steps": 99, "max_planner_calls": 99, "max_runtime_min": 60, "max_consecutive_failures": 9},
            token_budget=100)
b2.add_call("x", cloud=True, tokens_in=80, tokens_out=30)
assert b2.hit()[1] == "tokens" and b2.snapshot()["cloud_calls"] == 1
b2.register("a", {"max_fix_rounds": 2})
assert b2.add_fix_round("a") == 1 and b2.fix_rounds_left("a") == 1
print("budget ok")

# ── processes: run, timeout kills the tree, background server, kill_all ─────────────────────
code, out, status = procs.run(f'"{sys.executable}" -c "print(6*7)"', timeout=20)
assert (code, status) == (0, "ok") and "42" in out
code, out, status = procs.run(f'"{sys.executable}" -c "import sys; sys.exit(3)"', timeout=20)
assert code == 3
t0 = time.time()
code, out, status = procs.run(f'"{sys.executable}" -c "import time; time.sleep(30)"', timeout=1)
assert status == "timeout" and code is None and time.time() - t0 < 8
flag = {"v": False}
threading.Timer(0.5, lambda: flag.update(v=True)).start()
code, out, status = procs.run(f'"{sys.executable}" -c "import time; time.sleep(30)"', timeout=20,
                              should_stop=lambda: flag["v"])
assert status == "stopped"
port = procs.free_port()
srv = procs.start(f'"{sys.executable}" -m http.server {port} --bind 127.0.0.1', cwd=tmp)
for _ in range(60):
    if procs.port_open(port):
        break
    time.sleep(0.1)
assert urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).status == 200
assert procs.alive_count() >= 1
assert procs.kill_all() >= 1
time.sleep(0.3)
assert not procs.port_open(port) and procs.alive_count() == 0          # no orphan left behind
srv.cleanup()
print("procs ok")

# ── git worktrees: isolation, merge, conflict, checkpoint, rollback ────────────────────────────
root = Path(tempfile.mkdtemp()) / "build"
repo = Repo(root)
repo.init()
assert (root / ".git").exists() and repo.base == "main" and ".tandem/" in (root / ".gitignore").read_text()
wa, wb = repo.add_worktree("backend"), repo.add_worktree("frontend")
(wa / "backend").mkdir()
(wa / "backend" / "server.py").write_text("print('api')\n")
(wb / "frontend").mkdir()
(wb / "frontend" / "index.html").write_text("<h1>hi</h1>\n")
assert not (root / "backend").exists() and not (wb / "backend").exists()            # isolated
assert repo.uncommitted(wa) == ["backend/server.py"] and repo.changed_vs_base(wa) == ["backend/server.py"]
assert repo.commit_all(wa, "backend: api") and not repo.commit_all(wa, "nothing")
ok, conf = repo.merge_to_base("backend", "Merge backend")
assert ok and (root / "backend" / "server.py").exists()
t1 = repo.checkpoint("backend")
repo.commit_all(wb, "frontend: ui")
ok, conf = repo.merge_to_base("frontend", "Merge frontend")
assert ok and (root / "frontend" / "index.html").exists()
t2 = repo.checkpoint("frontend")
assert repo.checkpoints() == [t1, t2] == ["checkpoint-01-backend", "checkpoint-02-frontend"]
# a later agent's worktree starts from everything merged so far
wq = repo.add_worktree("qa")
assert (wq / "backend" / "server.py").exists() and (wq / "frontend" / "index.html").exists()
# bring the base into an existing worktree (soft dependency rebind)
wc = repo.add_worktree("docs")
(root / "NOTES.md").write_text("note\n")
git(root, "add", "-A")
git(root, "commit", "-m", "notes")
ok, _ = repo.merge_base_into(wc)
assert ok and (wc / "NOTES.md").exists()
# conflict: reported, aborted, base untouched
w1, w2 = repo.add_worktree("one"), repo.add_worktree("two")
(w1 / "shared.txt").write_text("from one\n")
(w2 / "shared.txt").write_text("from two\n")
repo.commit_all(w1, "one")
repo.commit_all(w2, "two")
assert repo.merge_to_base("one", "m1")[0]
ok, conf = repo.merge_to_base("two", "m2")
assert not ok and conf == ["shared.txt"] and (root / "shared.txt").read_text() == "from one\n"
assert not repo.dirty(root)
# revert paths written outside an agent's ownership
(w2 / "backend" / "server.py").write_text("hacked\n")
(w2 / "stray.txt").write_text("x")
repo.revert_paths(w2, ["backend/server.py", "stray.txt"])
assert (w2 / "backend" / "server.py").read_text() == "print('api')\n" and not (w2 / "stray.txt").exists()
# a modified tracked file (status " M path": leading space) is reported with its full path
w3 = repo.add_worktree("three")
(w3 / "backend" / "server.py").write_text("print('changed')\n")
assert repo.uncommitted(w3) == ["backend/server.py"], repo.uncommitted(w3)
assert repo.changed_vs_base(w3) == ["backend/server.py"]
# rollback
repo.rollback(t1)
assert (root / "backend" / "server.py").exists() and not (root / "frontend").exists()
assert "backend" in repo.diff_stat("frontend") or "frontend" in repo.diff_stat("frontend")
repo.remove_worktree("one")
assert not repo.wt_path("one").exists()
print("worktrees ok")
print("orchestrator core tests passed")
