"""Stage 2: critique the spec, then turn it into an AgentGraph adapted from a project template."""
from __future__ import annotations

import json

from orchestrator import library, schemas, validators
from orchestrator.ask import ask_json
from orchestrator.enhancer import spec_digest
from orchestrator.scheduler import PRIO_PM


def critique(rt, spec: dict) -> dict:
    prompt = (library.prompt("analyst.md") + "\n\n=== TASK: CRITIQUE ===\n"
              "Critique this spec: what is missing, risky or contradictory. Propose only small, concrete "
              "patches. Reply with the critique JSON object described above and nothing else.\n\n"
              "=== SPEC ===\n" + spec_digest(spec))
    return ask_json(rt, "cloud", prompt, schemas.validate_critique, agent="analyst", priority=PRIO_PM)


def role_summary() -> str:
    rows = []
    for name, r in library.roles().items():
        if name == "pm":
            continue
        rows.append(f"- {name}: kind={r.get('kind')}, model={r.get('model_role')}, "
                    f"owns {r.get('owned_paths')}, validators {r.get('validators')}")
    return "\n".join(rows)


def build_graph(rt, spec: dict, crit: dict = None) -> dict:
    tpl = library.template(spec["project_type"])
    tpl_text = json.dumps({k: tpl.get(k) for k in ("description", "contracts", "agents", "optional_agents",
                                                    "edges", "parallel_groups", "quality_checklist")}, indent=1)
    risks = ""
    if crit and (crit["risky"] or crit["missing"]):
        risks = "\n=== RISKS FROM THE CRITIQUE (plan for them) ===\n" + "\n".join(
            f"- {x}" for x in (crit["missing"] + crit["risky"])[:8])
    prompt = (library.prompt("analyst.md") + "\n\n=== TASK: AGENT GRAPH ===\n"
              "Build the AgentGraph for this spec by adapting the template. Keep the default agents unless "
              "you have a reason; add optional agents only when their 'when' applies; every addition or "
              "removal needs a line in \"reasons\". Reply with the AgentGraph JSON object and nothing else.\n\n"
              "=== SPEC ===\n" + spec_digest(spec) + risks +
              f"\n\n=== TEMPLATE for {spec['project_type']} ===\n" + tpl_text +
              "\n\n=== ROLE LIBRARY (use only these roles) ===\n" + role_summary() +
              "\n\n=== VALIDATORS (use only these ids) ===\n" + ", ".join(validators.IDS))
    return ask_json(rt, "cloud", prompt,
                    lambda d: schemas.validate_graph(d, library.roles(), set(validators.IDS)),
                    agent="analyst", priority=PRIO_PM)


def graph_from_template(spec: dict) -> dict:
    """The template's default graph, validated. Used by tests and as the editing baseline in the
    approval dialog; never used to hide a failed Analyst call."""
    tpl = library.template(spec["project_type"])
    return schemas.validate_graph({"project_type": spec["project_type"], "agents": tpl.get("agents", []),
                                   "edges": tpl.get("edges", []), "contracts": tpl.get("contracts", []),
                                   "parallel_groups": tpl.get("parallel_groups", [])},
                                  library.roles(), set(validators.IDS))
