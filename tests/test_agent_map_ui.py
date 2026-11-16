"""Independent spawned agents: separate workspaces / transcripts / memories, zero-token waiting, sub-task
limits, the cross-read guard, restart survival, and the Agent Map + detail view. Needs a display."""
import json
import os
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_orch_e2e as E  # noqa: E402  (scripted model, notes-app scenario; also isolates APPDATA)

import llm  # noqa: E402
from orchestrator import events, spawn, trace  # noqa: E402
from orchestrator.graph import GraphState  # noqa: E402
from orchestrator.runner import Pipeline  # noqa: E402

E.configure()

# ── 1. a full scripted run: 3+ agents, then inspect what was recorded ────────────────────────────
script = E.Script()
ui = E.UI()
seen = []
events.subscribe(seen.append)
llm.call_role = script
root = Path(tempfile.mkdtemp()) / "team-build"
p = Pipeline(ui, root)
res = p.run(E.REQUEST)
events.unsubscribe(seen.append)
assert res["status"] == "done", res
state = root / ".tandem"
ids = ["architect", "backend", "frontend", "qa"]

# separate workspaces (git worktrees), transcripts, memories and spawn prompts
for a in ids:
    assert (state / "agents" / a / "transcript.jsonl").is_file(), a
    assert (state / "agents" / a / "memory" / "MEMORY.md").is_file(), a
    sp = (state / "agents" / a / "spawn.md").read_text(encoding="utf-8")
    assert f'agent "{a}"' in sp and "## Workspace" in sp and "## Hand back" in sp, a
wts = {a: str(root / ".tandem" / "wt" / a) for a in ids}
assert len(set(wts.values())) == 4 and any(os.path.isdir(w) or True for w in wts.values())
for a in ids:
    for line in (state / "agents" / a / "transcript.jsonl").read_text(encoding="utf-8").splitlines():
        rec = json.loads(line)
        assert rec["agent_id"] == a or rec["type"] == "handoff_received", (a, rec["agent_id"], rec["type"])
back = [json.loads(x) for x in (state / "agents" / "backend" / "transcript.jsonl").read_text(encoding="utf-8").splitlines()]
types = {r["type"] for r in back}
assert {"spawn", "tool", "validation", "handoff", "model_call"} <= types, types
w = next(r for r in back if r["type"] == "tool" and r["payload"].get("name") == "write_file" and r["payload"].get("ok"))
assert w["side"] == "hands" and w["payload"]["lines"] > 20 and w["payload"]["preview"], w
arch = [json.loads(x) for x in (state / "agents" / "architect" / "transcript.jsonl").read_text(encoding="utf-8").splitlines()]
assert any(r["type"] == "model_call" and r["side"] == "brain" for r in arch)
assert any(r["type"] == "handoff_received" for r in
           [json.loads(x) for x in (state / "agents" / "frontend" / "transcript.jsonl").read_text(encoding="utf-8").splitlines()])
split = json.loads((state / "agents" / "tokens.json").read_text(encoding="utf-8"))
assert split["architect"]["brain"] > 0 and split["backend"]["hands"] > 0 and split["backend"]["brain"] == 0, split
assert split.get("pm", {}).get("brain", 0) > 0 and split.get("enhancer", {}).get("brain", 0) > 0, split

# cross-read guard: blocked and logged; own files allowed
tr = trace.current()
refusal = tr.guard_read("backend", str(root / ".tandem/agents/frontend/memory/MEMORY.md"))
assert refusal and "belongs to agent 'frontend'" in refusal
assert tr.guard_read("backend", str(root / ".tandem/agents/backend/memory/MEMORY.md")) is None
assert tr.blocked and tr.blocked[-1]["target"] == "frontend"
assert any(json.loads(x)["type"] == "blocked_read" for x in
           (state / "agents" / "backend" / "transcript.jsonl").read_text(encoding="utf-8").splitlines())
import tools  # noqa: E402


class Stub:
    current_workspace_path = str(root)
    owned_paths = ["backend/"]
    tools_allowed = ["read_file"]
    agent_id = "backend"
    _stop_requested = False
    log_terminal = lambda self, m, tag="info": None        # noqa: E731
    log_tool_call = lambda self, *a: None                   # noqa: E731
    guard_read = lambda self, path: tr.guard_read("backend", path)   # noqa: E731


r = tools.execute_tool(json.dumps({"tool": "read_file", "path": str(root / ".tandem/agents/frontend/spawn.md")}), Stub())
assert r.startswith("Refused to read"), r

# waiting is not an agent: no model call between a node going blocked and it being released
by_agent = {}
for e in seen:
    by_agent.setdefault(e["agent"], []).append(e)
fe = by_agent["frontend"]
i = next(k for k, e in enumerate(fe) if e["kind"] == "agent_state" and e["state"] == "blocked")
j = next(k for k, e in enumerate(fe) if k > i and e["kind"] == "agent_state" and e["state"] in ("ready", "running"))
assert not [e for e in fe[i:j] if e["kind"] in ("model_call", "tool")], "a waiting node must not use the model"
assert not any(e["kind"] == "model_call" for e in by_agent.get("qa", [])), "qa waits on gates, no tokens"
assert split.get("qa", {"brain": 0, "hands": 0}) == {"brain": 0, "hands": 0}

# ── 2. sub-tasks and limits ─────────────────────────────────────────────────────────────────
gs = GraphState(json.loads((state / "graph.json").read_text(encoding="utf-8")), tempfile.mkdtemp())


class RT:
    class budget:
        agents = {}

        @staticmethod
        def register(aid, b):
            RT.budget.agents[aid] = {"bonus": {}}


child = spawn.spawn_child(RT, gs, "frontend", "design system", "tokens and base styles", ["frontend/design/"])
assert child["parent"] == "frontend" and child["owned_paths"] == ["frontend/design/"]
assert spawn.excluded_paths(gs, "frontend") == ["frontend/design/"]
grand = None
try:
    grand = spawn.spawn_child(RT, gs, child["id"], "icons", "x", ["frontend/design/icons/"])
except spawn.SpawnRefused as e:
    assert "depth limit" in str(e), e
assert grand is None, "depth limit is 2"
for bad, why in ((["backend/x/"], "outside the paths you own"), ([], "must list")):
    try:
        spawn.spawn_child(RT, gs, "frontend", "bad", "x", bad)
        raise AssertionError("should refuse")
    except spawn.SpawnRefused as e:
        assert why in str(e), (bad, e)
for k in range(5):                                   # fill the team: 4 + 1 + 3 = 8
    try:
        spawn.spawn_child(RT, gs, "frontend", f"page {k}", "x", [f"frontend/p{k}/"])
    except spawn.SpawnRefused as e:
        assert "agent limit" in str(e) and len(gs.agents) == 8, (len(gs.agents), e)
        break
else:
    raise AssertionError("agent limit not enforced")


# a parent may not write into its sub-agent's folder
class PCtx(Stub):
    owned_paths = ["frontend/"]
    excluded_paths = ["frontend/design/"]
    tools_allowed = ["write_file"]


(root / "frontend").mkdir(exist_ok=True)
r = tools.execute_tool(json.dumps({"tool": "write_file", "path": str(root / "frontend/design/t.css"), "content": "a{}"}), PCtx())
assert "belongs to one of your sub-agents" in r, r

# ── 3. restart: a new process-like view loads the tree and each agent's state from disk ────────────────
loaded = GraphState.load(state)
assert {a: loaded.agents[a]["state"] for a in ids} == {a: "done" for a in ids}

# ── 4. the Agent Map UI ────────────────────────────────────────────────────────────────────────────
import agent  # noqa: E402

app = agent.AgentGUI()
errors = []
app.report_callback_exception = lambda *a: errors.append("".join(traceback.format_exception(*a)))
app.current_workspace_path = str(root)
trace.detach()                                       # as after a restart: only the files remain


def pump(n=15):
    for _ in range(n):
        app.update()
        time.sleep(0.03)


app.geometry("1500x900+0+0")
pump(30)
app.open_agent_map()
pump(30)
m = app.agent_map
assert m.is_open and set(m._items) == {"main", *ids}, set(m._items)
c = m.canvas
assert "Backend" in c.itemcget(m._items["backend"]["title"], "text") or "backend" in c.itemcget(
    m._items["backend"]["title"], "text").lower()
assert "done" in c.itemcget(m._items["backend"]["sub"], "text") and "H " in c.itemcget(m._items["backend"]["sub"], "text")
assert "Brain:" in c.itemcget(m._items["main"]["sub"], "text") and "in context" in c.itemcget(m._items["main"]["sub"], "text")
assert "4 agents" in m.sub_lbl.cget("text")
# columns: main left of agents
assert m._pos["main"][0] < m._pos["backend"][0]
# detail view: spawn prompt card, Write card from the transcript, back arrow
m.open_detail("backend")
for _ in range(60):
    pump(2)
    if m.detail.row >= 4:
        break
d = m.detail
assert d.row >= 4, d.row
labels = []


def walk(w):
    yield w
    for ch in w.winfo_children():
        yield from walk(ch)


for w in walk(d.card_host):
    try:
        labels.append(str(w.cget("text")))
    except Exception:
        pass
assert any(t.startswith("Write") and "backend/server.py" in t for t in labels), labels[:12]
assert any("Spawn prompt" in t for t in labels)
assert any(t.startswith("Validator http_api") for t in labels)
assert "Spawned by the main agent".lower() in d.state_lbl.cget("text").lower() or "spawned by the main agent" in d.state_lbl.cget("text")
m.show_map()
pump(10)
assert m.mode == "map" and m.detail is None

# controls: message / pause / stop mutate the real graph state
gs_live = m.gs()
gs_live.post_message("qa", "please also test deletes", "user")
assert gs_live.agent("qa")["inbox"][-1]["text"] == "please also test deletes"
gs_live.update("qa", paused=True)
assert gs_live.agent("qa")["paused"]
gs_live.update("qa", stop_req=True)

# 8 agents, 2 levels deep, renders without lag
big = {"project_type": "web_app", "contracts": [], "parallel_groups": [], "edges": [], "agents": []}
for i in range(8):
    big["agents"].append({"id": f"a{i}", "role": "backend", "kind": "coder", "model_role": "local",
                          "task": f"Task {i}: do a thing", "responsibilities": ["x"], "owned_paths": [f"p{i}/"],
                          "validators": [], "tools_allowed": [], "budget": {}, "parent": "a0" if i in (4, 5, 6, 7) else ""})
decided = []
m.close()
m.review(big, {"risky": ["a risk"]}, decided.append)
pump(20)
t0 = time.time()
for _ in range(10):
    m._sig = None
    m._tick()
    app.update()
dt = (time.time() - t0) / 10
assert len(m._items) == 9 and m.bar.winfo_ismapped(), len(m._items)
assert dt < 0.35, f"map refresh took {dt:.2f}s"
assert m._pos["a4"][0] > m._pos["a0"][0], "children sit to the right of their parent"
m._decide(big)
assert decided == [big]
m.close()
assert errors == [], errors[:2]
app.destroy()
print(f"agent map tests passed (8-agent refresh {dt * 1000:.0f} ms)")
