"""Spawning: the self-contained spawn prompt, and sub-tasks (children) with depth / count limits.

The spawn prompt is an agent's ENTIRE starting context (plus its own memory): task, workspace,
owned paths, contracts, acceptance checks and what to hand back. It never needs the main
conversation. Children are ordinary graph agents with `parent` set, so the scheduler, merge,
validators and persistence treat them like any other agent."""
from __future__ import annotations

import json
import re
from pathlib import Path

import settings
from orchestrator import contracts, schemas, trace


class SpawnRefused(Exception):
    pass


def limits() -> dict:
    o = settings.get().orchestration()
    return {"max_depth": int(o.get("max_depth", 2)), "max_agents": int(o.get("max_agents", 8))}


def depth_of(gs, aid: str) -> int:
    d, seen = 1, set()
    while gs.agents[aid].get("parent") and aid not in seen:
        seen.add(aid)
        aid = gs.agents[aid]["parent"]
        d += 1
    return d


def children(gs, aid: str) -> list:
    return [a["id"] for a in gs.agents.values() if a.get("parent") == aid and a["state"] != "dropped"]


def excluded_paths(gs, aid: str) -> list:
    """Paths a parent handed to its children: it may no longer write there."""
    out = []
    for c in children(gs, aid):
        out += gs.agents[c]["owned_paths"]
    return out


def build_spawn_prompt(rt, gs, agent: dict, workspace) -> str:
    spec = getattr(rt, "spec", None) or {}
    parts = [f"# Spawn prompt for agent \"{agent['id']}\" ({agent['role']})",
             f"You were spawned by {'agent ' + agent['parent'] if agent.get('parent') else 'the main agent'}. "
             "This prompt is your whole starting context; you cannot see the main conversation.",
             f"\n## Task\n{agent['task']}",
             "\n## Responsibilities\n" + "\n".join(f"- {r}" for r in agent["responsibilities"]),
             f"\n## Workspace\n{workspace}\nYou may write ONLY inside: "
             f"{', '.join(agent['owned_paths']) or '(nothing)'}"]
    ex = excluded_paths(gs, agent["id"])
    if ex:
        parts.append("Your sub-agents own (do not write there): " + ", ".join(ex))
    if spec:
        parts.append(f"\n## Project\nGoal: {spec.get('goal', '')}\nMust-have: "
                     + "; ".join(spec.get("features", {}).get("must", [])[:10])
                     + f"\nStack: {json.dumps(spec.get('stack', {}))}")
        acc = [c for c in spec.get("acceptance_criteria", []) if c.get("check") != "manual"]
        if acc:
            parts.append("\n## Acceptance checks (real validators run these)\n" + "\n".join(
                f"- {c['id']}: {c['text']}" for c in acc[:10]))
    cdir = Path(workspace) / "contracts"
    if cdir.is_dir():
        parts.append("\n## Contracts (read-only)\n" + contracts.digest(cdir))
    waiting = gs.deps(agent["id"])
    if waiting:
        parts.append("\n## Depends on\n" + ", ".join(waiting))
    parts.append("\n## Validators for your work\n" + (", ".join(agent["validators"]) or "none"))
    parts.append("\n## Hand back\nWhen done, call step_done with 1-3 sentences: what you built, where, how you "
                 "checked it, and anything the next agent must know. You may call remember to keep private notes, "
                 "and spawn_subtask for a clearly separate slice (limits apply).")
    return "\n".join(parts)


def write_spawn_prompt(rt, gs, agent: dict, workspace) -> str:
    text = build_spawn_prompt(rt, gs, agent, workspace)
    tr = trace.current()
    if tr is not None:
        tr.spawn_path(agent["id"]).write_text(text, encoding="utf-8")
        mp = tr.memory_path(agent["id"])
        if not mp.exists() or not mp.read_text(encoding="utf-8").strip():
            mp.write_text(f"# Memory for {agent['id']}\n- Task: {agent['task'][:200]}\n", encoding="utf-8")
    return text


def spawn_child(rt, gs, parent_id: str, title: str, task: str, paths: list) -> dict:
    """Add a sub-agent under `parent_id`. Raises SpawnRefused with a reason the agent can read."""
    lim = limits()
    parent = gs.agents[parent_id]
    if depth_of(gs, parent_id) >= lim["max_depth"]:
        raise SpawnRefused(f"depth limit reached ({lim['max_depth']} levels); do this work yourself")
    live = [a for a in gs.agents.values() if a["state"] != "dropped"]
    if len(live) >= lim["max_agents"]:
        raise SpawnRefused(f"agent limit reached ({lim['max_agents']} agents); do this work yourself")
    if "spawn_subtask" not in parent.get("tools_allowed", []):
        raise SpawnRefused("this role may not spawn sub-tasks")
    rel = [schemas.norm_path(p) for p in paths if str(p).strip()]
    if not rel:
        raise SpawnRefused('"paths" must list the folder(s) the sub-task will own, inside your own paths')
    for p in rel:
        if not schemas.owns(parent["owned_paths"], p):
            raise SpawnRefused(f"'{p}' is outside the paths you own ({', '.join(parent['owned_paths'])})")
        if any(schemas.paths_overlap(p, o) for o in excluded_paths(gs, parent_id)):
            raise SpawnRefused(f"'{p}' already belongs to another sub-task")
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:24] or "task"
    cid = f"{parent_id}-{slug}"
    n = 2
    while cid in gs.agents:
        cid = f"{parent_id}-{slug}-{n}"
        n += 1
    child = {"id": cid, "role": parent["role"], "model_role": parent["model_role"], "parent": parent_id,
             "responsibilities": [task.strip()[:400] or title], "task": f"{title}: {task.strip()[:300]}",
             "owned_paths": rel, "validators": ["files"], "tools_allowed": [
                 t for t in parent["tools_allowed"] if t != "spawn_subtask"] + (
                 ["spawn_subtask"] if depth_of(gs, parent_id) + 1 < lim["max_depth"] else []),
             "budget": dict(parent["budget"])}
    gs.add_agent(child, [])
    rt.budget.register(cid, gs.agent(cid)["budget"])
    return gs.agent(cid)
