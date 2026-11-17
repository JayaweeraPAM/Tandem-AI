"""Trio schemas (docs/PLANNER_REVIEWER_CODER.md §11). Each schema is a small field table; `validate(name, d)`
returns a normalised copy or raises SchemaError with a message precise enough to quote back for the one retry.
Nothing a model produced is acted on before it passes through here."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Tuple

from orchestrator.schemas import SchemaError, extract_json  # noqa: F401  (re-exported)

EXAMPLES = Path(__file__).resolve().parent.parent / "prompts" / "trio" / "examples"

# field: (type, required, extra)   type in str|int|num|bool|list|dict|enum ; extra = enum values or list item schema
STR, INT, NUM, BOOL, LIST, DICT, ENUM = "str", "int", "num", "bool", "list", "dict", "enum"

SCHEMAS: Dict[str, Dict[str, Tuple[str, bool, Any]]] = {
    "SubAgentDef": {
        "id": (STR, True, None), "type": (ENUM, True, ("builder", "validator")), "scope": (STR, False, None),
        "goal": (STR, True, None), "owned_paths": (LIST, True, STR), "roles": (DICT, False, None),
        "dependencies": (LIST, False, STR), "contracts": (DICT, False, None), "budget": (DICT, False, None),
        "tier_bar": (STR, False, None)},
    "ProjectPlan": {
        "spec": (DICT, True, None), "mode": (ENUM, True, ("single", "multi")),
        "tier": (ENUM, True, ("simple", "normal", "premium")), "team": (LIST, True, "SubAgentDef"),
        "questions": (LIST, False, STR), "assumptions": (LIST, False, STR)},
    "WireframeSet": {
        "page": (STR, True, None), "state": (STR, True, None), "breakpoint": (ENUM, True, ("desktop", "tablet", "mobile")),
        "ascii": (STR, True, None), "legend": (STR, False, None), "intent": (STR, False, None), "regions": (LIST, True, DICT)},
    "LayoutAssertions": {"page": (STR, True, None), "assertions": (LIST, True, DICT),
                         "default_tolerance": (NUM, False, None)},
    "DesignSpec": {
        "tokens": (DICT, True, None), "breakpoints": (DICT, True, None), "grid": (DICT, False, None),
        "components": (DICT, True, None), "a11y": (LIST, False, STR)},
    "FileSpec": {
        "path": (STR, True, None), "purpose": (STR, True, None), "depends_on": (LIST, False, STR),
        "must_contain": (LIST, True, STR), "exact_values": (DICT, False, None), "behavior": (LIST, False, STR),
        "forbidden": (LIST, False, STR), "context_pack": (DICT, False, None), "acceptance_checks": (LIST, True, STR)},
    "CoderResult": {"path": (STR, True, None), "content": (STR, True, None), "done_reason": (STR, False, None)},
    "FileReview": {"path": (STR, True, None), "verdict": (ENUM, True, ("approve", "fix")),
                   "fixes": (LIST, False, STR), "notes": (STR, False, None)},
    "ChangeRequest": {"path": (STR, True, None), "reason": (STR, True, None), "fixes": (LIST, True, STR),
                      "from_ticket": (STR, False, None)},
    "ContractChangeRequest": {"agent": (STR, True, None), "contract": (STR, True, None), "change": (STR, True, None),
                              "breaking": (BOOL, True, None), "reason": (STR, True, None)},
    "Handoff": {"from": (STR, True, None), "to": (LIST, False, STR), "artifacts": (LIST, True, STR),
                "summary": (STR, True, None), "contract_version": (INT, True, None)},
    "Ticket": {"id": (STR, True, None), "owner": (STR, True, None), "scenario": (STR, True, None),
               "evidence": (STR, True, None), "severity": (ENUM, True, ("low", "medium", "high"))},
    "TestPlan": {"validator": (STR, True, None), "scenarios": (LIST, True, DICT)},
    "ScenarioResult": {"scenario": (STR, True, None), "passed": (BOOL, True, None), "evidence": (STR, True, None),
                       "mode": (ENUM, False, ("real", "mock"))},
    "ValidationReport": {"validator": (STR, True, None), "results": (LIST, True, "ScenarioResult"),
                         "passed": (INT, True, None), "total": (INT, True, None)},
    "ReplanRequest": {"agent": (STR, True, None), "reason": (STR, True, None), "evidence": (STR, True, None)},
}


def _check(name: str, field: str, kind: str, extra, v):
    where = f"{name}.{field}"
    if kind == STR:
        if not isinstance(v, str) or not v.strip():
            raise SchemaError(f'"{where}" must be a non-empty string')
        return v.strip()
    if kind == INT:
        if isinstance(v, bool) or not isinstance(v, int):
            raise SchemaError(f'"{where}" must be an integer')
        return v
    if kind == NUM:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise SchemaError(f'"{where}" must be a number')
        return v
    if kind == BOOL:
        if not isinstance(v, bool):
            raise SchemaError(f'"{where}" must be true or false')
        return v
    if kind == DICT:
        if not isinstance(v, dict):
            raise SchemaError(f'"{where}" must be an object')
        return v
    if kind == ENUM:
        s = str(v).strip().lower() if v is not None else ""
        if s not in extra:
            raise SchemaError(f'"{where}" must be one of {", ".join(extra)}')
        return s
    if kind == LIST:
        if not isinstance(v, list):
            raise SchemaError(f'"{where}" must be an array')
        out = []
        for i, item in enumerate(v):
            if extra in SCHEMAS:
                out.append(validate(extra, item))
            elif extra:
                out.append(_check(name, f"{field}[{i}]", extra, None, item))
            else:
                out.append(item)
        return out
    raise SchemaError(f"unknown kind {kind}")


def validate(name: str, d) -> dict:
    if name not in SCHEMAS:
        raise SchemaError(f"unknown schema {name}")
    if isinstance(d, str):
        d = extract_json(d)
    if not isinstance(d, dict):
        raise SchemaError(f"{name} must be a JSON object")
    out = {}
    for field, (kind, req, extra) in SCHEMAS[name].items():
        if field not in d or d[field] is None:
            if req:
                raise SchemaError(f'"{name}.{field}" is required')
            continue
        if not req and kind == STR and isinstance(d[field], str) and not d[field].strip():
            out[field] = ""
            continue
        out[field] = _check(name, field, kind, extra, d[field])
    unknown = sorted(set(d) - set(SCHEMAS[name]))
    if unknown:
        raise SchemaError(f'{name} has unknown fields: {", ".join(unknown)}')
    if name == "FileReview" and out["verdict"] == "fix" and not out.get("fixes"):
        raise SchemaError('"FileReview.fixes" must list at least one fix when verdict is "fix"')
    return out


def example(name: str) -> dict:
    return json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))
