"""JSON schemas for the orchestrator: EnhancedSpec, AgentGraph, Handoff, ValidationReport,
ContractChangeRequest. Plain dicts in, normalised plain dicts out. Anything a model produced is
validated here; a SchemaError message is precise enough to quote back for the one retry."""
from __future__ import annotations

import re
from typing import Dict, List

from plan import PlanError, extract_json  # noqa: F401  (re-exported)

PROJECT_TYPES = ("web_app", "api_service", "cli_tool", "desktop_app", "ml_pipeline", "mobile_web")
MODEL_ROLES = ("cloud", "local")
EDGE_KINDS = ("hard", "soft")
CHECK_KINDS = ("api", "ui", "command", "manual")
AGENT_STATES = ("pending", "ready", "running", "validating", "blocked", "failed", "done", "dropped")
DEFAULT_BUDGET = {"max_steps": 40, "max_model_calls": 60, "max_fix_rounds": 4}
MAX_BLOCKING_QUESTIONS = 3


class SchemaError(PlanError):
    """Model output did not match a schema."""


def _s(v) -> str:
    return str(v).strip() if v is not None else ""


def _strs(v) -> List[str]:
    if isinstance(v, str):
        return [v.strip()] if v.strip() else []
    if isinstance(v, (list, tuple)):
        return [_s(x) for x in v if _s(x)]
    return []


# ── EnhancedSpec ──────────────────────────────────────────────────────────────

def validate_spec(d: dict) -> dict:
    if not isinstance(d, dict):
        raise SchemaError("EnhancedSpec must be a JSON object")
    goal = _s(d.get("goal"))
    if not goal:
        raise SchemaError('"goal" is required')
    ptype = _s(d.get("project_type")).lower()
    if ptype not in PROJECT_TYPES:
        raise SchemaError(f'"project_type" must be one of {", ".join(PROJECT_TYPES)}')
    f = d.get("features")
    if not isinstance(f, dict):
        raise SchemaError('"features" must be an object with must / should / could arrays')
    features = {k: _strs(f.get(k)) for k in ("must", "should", "could")}
    if not features["must"]:
        raise SchemaError('"features.must" needs at least one item')
    stack = d.get("stack")
    if not isinstance(stack, dict) or not stack:
        raise SchemaError('"stack" must be a non-empty object (e.g. backend, frontend, database)')
    stack = {str(k): _s(v) for k, v in stack.items()}
    raw_ac = d.get("acceptance_criteria")
    if not isinstance(raw_ac, list) or not raw_ac:
        raise SchemaError('"acceptance_criteria" must be a non-empty array')
    ac = []
    for i, item in enumerate(raw_ac, 1):
        if isinstance(item, str):
            item = {"text": item}
        if not isinstance(item, dict) or not _s(item.get("text")):
            raise SchemaError(f"acceptance_criteria[{i - 1}] needs a text")
        check = _s(item.get("check")).lower() or "manual"
        if check not in CHECK_KINDS:
            raise SchemaError(f'acceptance_criteria[{i - 1}].check must be one of {", ".join(CHECK_KINDS)}')
        ac.append({"id": _s(item.get("id")) or f"AC{i}", "text": _s(item["text"]), "check": check,
                   "how": _s(item.get("how"))})
    questions = []
    for i, q in enumerate(d.get("open_questions") or []):
        if isinstance(q, str):
            q = {"question": q}
        if not isinstance(q, dict) or not _s(q.get("question")):
            raise SchemaError(f"open_questions[{i}] needs a question")
        blocking = bool(q.get("blocking"))
        default = _s(q.get("default"))
        if not blocking and not default:
            raise SchemaError(f'open_questions[{i}] is non-blocking, so it needs a "default" '
                              "(the assumption you will proceed with)")
        questions.append({"question": _s(q["question"]), "blocking": blocking, "default": default})
    if sum(1 for q in questions if q["blocking"]) > MAX_BLOCKING_QUESTIONS:
        raise SchemaError(f"at most {MAX_BLOCKING_QUESTIONS} blocking questions; turn the rest into "
                          "assumptions with a default")
    return {"goal": goal, "users": _strs(d.get("users")), "project_type": ptype, "features": features,
            "non_functional": _strs(d.get("non_functional")), "stack": stack,
            "acceptance_criteria": ac, "assumptions": _strs(d.get("assumptions")),
            "open_questions": questions}


def validate_critique(d: dict) -> dict:
    if not isinstance(d, dict):
        raise SchemaError("critique must be a JSON object")
    out = {k: _strs(d.get(k)) for k in ("missing", "risky", "contradictory")}
    patches = d.get("spec_patches") or {}
    if not isinstance(patches, dict):
        raise SchemaError('"spec_patches" must be an object')
    out["spec_patches"] = {
        "add_must": _strs(patches.get("add_must")),
        "add_non_functional": _strs(patches.get("add_non_functional")),
        "add_assumptions": _strs(patches.get("add_assumptions")),
        "add_acceptance_criteria": [x for x in (patches.get("add_acceptance_criteria") or [])
                                    if isinstance(x, (dict, str))],
    }
    return out


def apply_critique(spec: dict, critique: dict) -> dict:
    p = critique["spec_patches"]
    spec = dict(spec, features=dict(spec["features"]))
    spec["features"]["must"] = list(dict.fromkeys(spec["features"]["must"] + p["add_must"]))
    spec["non_functional"] = list(dict.fromkeys(spec["non_functional"] + p["add_non_functional"]))
    spec["assumptions"] = list(dict.fromkeys(spec["assumptions"] + p["add_assumptions"]))
    ac = list(spec["acceptance_criteria"])
    for item in p["add_acceptance_criteria"]:
        item = {"text": item} if isinstance(item, str) else item
        if _s(item.get("text")):
            check = _s(item.get("check")).lower()
            ac.append({"id": f"AC{len(ac) + 1}", "text": _s(item["text"]),
                       "check": check if check in CHECK_KINDS else "manual", "how": _s(item.get("how"))})
    spec["acceptance_criteria"] = ac
    return spec


# ── paths / ownership ────────────────────────────────────────────────────────────

def norm_path(p: str) -> str:
    p = _s(p).replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    return p


def _check_rel(p: str, what: str) -> str:
    q = norm_path(p)
    if not q or q.startswith("/") or re.match(r"^[A-Za-z]:", q) or ".." in q.split("/"):
        raise SchemaError(f"{what}: '{p}' must be a relative path inside the project")
    if q.strip("/").split("/")[0] in (".tandem", ".git"):
        raise SchemaError(f"{what}: '{p}' is reserved")
    return q


def owns(owned_paths: List[str], rel: str) -> bool:
    """True if `rel` (project-relative) falls inside one of the owned paths. A path ending in '/'
    is a directory; anything else is one exact file."""
    rel = norm_path(rel)
    for o in owned_paths:
        o = norm_path(o)
        if o.endswith("/"):
            if rel.startswith(o) or rel == o.rstrip("/"):
                return True
        elif rel == o:
            return True
    return False


def paths_overlap(a: str, b: str) -> bool:
    a, b = norm_path(a), norm_path(b)
    if a == b:
        return True
    if a.endswith("/") and b.startswith(a):
        return True
    if b.endswith("/") and a.startswith(b):
        return True
    return False


# ── AgentGraph ────────────────────────────────────────────────────────────────────

def validate_graph(d: dict, roles: Dict[str, dict], validator_ids) -> dict:
    """`roles` is the role library (templates/roles.json); missing agent fields default from it."""
    if not isinstance(d, dict):
        raise SchemaError("AgentGraph must be a JSON object")
    raw = d.get("agents")
    if not isinstance(raw, list) or not raw:
        raise SchemaError('"agents" must be a non-empty array')
    agents, seen = [], set()
    for i, a in enumerate(raw):
        if not isinstance(a, dict):
            raise SchemaError(f"agents[{i}] must be an object")
        role = _s(a.get("role")).lower()
        if role == "pm":
            continue                      # the PM is the supervisor, not a graph node
        if role not in roles:
            raise SchemaError(f"agents[{i}].role '{role}' is not in the role library "
                              f"({', '.join(sorted(r for r in roles if r != 'pm'))})")
        lib = roles[role]
        aid = re.sub(r"[^a-z0-9_-]", "-", _s(a.get("id")).lower()) or role
        if aid in seen:
            raise SchemaError(f'duplicate agent id "{aid}"')
        seen.add(aid)
        model_role = _s(a.get("model_role")).lower() or lib.get("model_role", "local")
        if model_role not in MODEL_ROLES:
            raise SchemaError(f'agents[{i}].model_role must be "cloud" or "local"')
        owned = [_check_rel(p, f"agent {aid} owned_paths")
                 for p in (_strs(a.get("owned_paths")) or lib.get("owned_paths", []))]
        validators = _strs(a.get("validators")) if "validators" in a else list(lib.get("validators", []))
        bad = [v for v in validators if v not in validator_ids]
        if bad:
            raise SchemaError(f"agent {aid}: unknown validator(s) {bad}; allowed: "
                              f"{', '.join(sorted(validator_ids))}")
        tools = _strs(a.get("tools_allowed")) or list(lib.get("tools_allowed", []))
        bad = [t for t in tools if t not in lib.get("tools_allowed", tools)]
        if bad:
            raise SchemaError(f"agent {aid}: role {role} may not use tool(s) {bad}")
        budget = dict(DEFAULT_BUDGET)
        budget.update(lib.get("budget") or {})
        for k, v in (a.get("budget") or {}).items():
            if k in DEFAULT_BUDGET and isinstance(v, (int, float)) and v > 0:
                budget[k] = int(v)
        resp = _strs(a.get("responsibilities"))
        if not resp:
            raise SchemaError(f"agent {aid} needs responsibilities")
        agents.append({"id": aid, "role": role, "kind": lib.get("kind", "coder"), "model_role": model_role,
                       "responsibilities": resp, "task": _s(a.get("task")) or "; ".join(resp),
                       "inputs": _strs(a.get("inputs")), "outputs": _strs(a.get("outputs")),
                       "owned_paths": owned, "tools_allowed": tools, "validators": validators,
                       "budget": budget, "parent": _s(a.get("parent"))})
    if not agents:
        raise SchemaError("the graph has no agents besides the PM")
    ids = {a["id"] for a in agents}

    for i, a in enumerate(agents):                       # owned paths never overlap
        for b in agents[i + 1:]:
            if a.get("parent") == b["id"] or b.get("parent") == a["id"]:
                continue                                 # a parent hands a sub-folder to its sub-agent
            for pa in a["owned_paths"]:
                for pb in b["owned_paths"]:
                    if paths_overlap(pa, pb):
                        raise SchemaError(f"agents {a['id']} and {b['id']} both own '{pa}' / '{pb}'; "
                                          "owned_paths must not overlap")
    for a in agents:
        if a["role"] != "architect" and any(paths_overlap(p, "contracts/") for p in a["owned_paths"]):
            raise SchemaError(f"agent {a['id']}: only the architect may own contracts/")

    edges = []
    for i, e in enumerate(d.get("edges") or []):
        if not isinstance(e, dict):
            raise SchemaError(f"edges[{i}] must be an object")
        frm, to = _s(e.get("from")).lower(), _s(e.get("to")).lower()
        if frm == "pm" or to == "pm":
            continue
        if frm not in ids or to not in ids or frm == to:
            raise SchemaError(f"edges[{i}] references unknown agent(s): {frm} -> {to}")
        kind = _s(e.get("kind")).lower() or "hard"
        if kind not in EDGE_KINDS:
            raise SchemaError(f'edges[{i}].kind must be "hard" or "soft"')
        edges.append({"from": frm, "to": to, "kind": kind, "handoff_artifact": _s(e.get("handoff_artifact"))})
    _check_acyclic(ids, edges)

    contracts = [_check_rel(c, "contracts") for c in _strs(d.get("contracts"))]
    archs = [a for a in agents if a["role"] == "architect"]
    if contracts and len(archs) != 1:
        raise SchemaError("a graph with contracts needs exactly one architect agent")
    if archs:                                            # contracts come first: everyone waits for them
        arch = archs[0]["id"]
        have = {(e["from"], e["to"]) for e in edges}
        for a in agents:
            if a["id"] != arch and (arch, a["id"]) not in have:
                edges.append({"from": arch, "to": a["id"], "kind": "hard", "handoff_artifact": "contracts/"})
        for e in edges:
            if e["from"] == arch:
                e["kind"] = "hard"
        _check_acyclic(ids, edges)
    groups = []
    for g in d.get("parallel_groups") or []:
        g = [x for x in _strs(g) if x in ids]
        if len(g) > 1:
            groups.append(g)
    ptype = _s(d.get("project_type")).lower()
    return {"project_type": ptype if ptype in PROJECT_TYPES else "", "agents": agents, "edges": edges,
            "contracts": contracts, "parallel_groups": groups, "reasons": _strs(d.get("reasons"))}


def _check_acyclic(ids, edges) -> None:
    deps = {i: set() for i in ids}
    for e in edges:
        deps[e["to"]].add(e["from"])
    done, visiting = set(), set()

    def visit(n, trail):
        if n in done:
            return
        if n in visiting:
            raise SchemaError("the agent graph has a dependency cycle: " + " -> ".join(trail + [n]))
        visiting.add(n)
        for m in sorted(deps[n]):
            visit(m, trail + [n])
        visiting.discard(n)
        done.add(n)
    for n in sorted(ids):
        visit(n, [])


def topo_layers(graph: dict) -> List[List[str]]:
    """Agents grouped by dependency depth (layer 0 has no dependencies). For display and ordering."""
    deps = {a["id"]: set() for a in graph["agents"]}
    for e in graph["edges"]:
        deps[e["to"]].add(e["from"])
    depth = {}

    def d(n):
        if n not in depth:
            depth[n] = 0 if not deps[n] else 1 + max(d(m) for m in deps[n])
        return depth[n]
    layers: Dict[int, List[str]] = {}
    for a in graph["agents"]:
        layers.setdefault(d(a["id"]), []).append(a["id"])
    return [layers[k] for k in sorted(layers)]


# ── Handoff / ValidationReport / PM ops ────────────────────────────────────────────────

def make_handoff(frm, to, artifacts, summary, validated, known_issues=None, next_expectations=None,
                 facts=None) -> dict:
    words = _s(summary).split()
    if len(words) > 200:
        summary = " ".join(words[:200]) + " ..."
    return {"from": frm, "to": list(to), "artifacts": list(artifacts)[:60], "summary": _s(summary),
            "validated": list(validated), "known_issues": _strs(known_issues),
            "next_expectations": _strs(next_expectations), "facts": dict(facts or {})}


def make_report(validator, agent, passed, mode="real", commands=None, checks=None, evidence="",
                suggested_fixes=None, duration_ms=0, skipped="") -> dict:
    ev = _s(evidence)
    if len(ev) > 2500:
        ev = ev[:1200] + "\n... [trimmed] ...\n" + ev[-1200:]
    return {"validator": validator, "agent": agent, "passed": bool(passed), "mode": mode,
            "commands": list(commands or []), "checks": list(checks or []), "evidence": ev,
            "suggested_fixes": _strs(suggested_fixes), "duration_ms": int(duration_ms), "skipped": skipped}


PM_OPS = ("retry_agent", "route_fix", "add_agent", "drop_agent", "reassign_model", "add_edge",
          "approve_contract_change", "reject_contract_change", "stop")


def validate_pm_ops(d: dict) -> dict:
    if not isinstance(d, dict):
        raise SchemaError("PM reply must be a JSON object")
    ops = d.get("ops")
    if not isinstance(ops, list) or not ops:
        raise SchemaError('"ops" must be a non-empty array')
    for i, o in enumerate(ops):
        if not isinstance(o, dict) or o.get("op") not in PM_OPS:
            raise SchemaError(f"ops[{i}].op must be one of {', '.join(PM_OPS)}")
    return {"ops": ops, "note": _s(d.get("note"))}


def validate_done_check(d: dict) -> dict:
    if not isinstance(d, dict) or "done" not in d:
        raise SchemaError('done-check must be an object with "done" (true/false)')
    crit = []
    for c in d.get("criteria") or []:
        if isinstance(c, dict) and _s(c.get("id")):
            crit.append({"id": _s(c["id"]), "status": _s(c.get("status")).lower() or "unverified",
                         "evidence": _s(c.get("evidence"))})
    return {"done": bool(d.get("done")), "summary": _s(d.get("summary")), "criteria": crit,
            "follow_ups": _strs(d.get("follow_ups"))}
