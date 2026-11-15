"""Contracts: the shared source of truth between agents, kept under contracts/ in the repo.

  openapi.json     the API
  api_checks.json  ordered HTTP checks that prove the API on a live server
  ui_checks.json   Playwright flows + selectors the UI must expose
  runtime.json     how to install / start / health-check each service
  cli_checks.json  command cases with expected output (CLI / ML projects)
  VERSION          integer, bumped on every accepted change

Only the Architect writes here. Everything in this module is deterministic code: parsing,
validation, a small JSON-Schema subset validator, and digests for prompts.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

METHODS = ("get", "post", "put", "patch", "delete", "head", "options")
DIR = "contracts"


class ContractError(Exception):
    pass


def load(path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ContractError(f"{Path(path).name} does not exist")
    except ValueError as e:
        raise ContractError(f"{Path(path).name} is not valid JSON: {e}")


def load_optional(path) -> Optional[dict]:
    return load(path) if Path(path).is_file() else None


# ── versions ────────────────────────────────────────────────────────────────────

def version(contracts_dir) -> int:
    try:
        return int((Path(contracts_dir) / "VERSION").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return 0


def bump_version(contracts_dir) -> int:
    v = version(contracts_dir) + 1
    (Path(contracts_dir) / "VERSION").write_text(f"{v}\n", encoding="utf-8")
    return v


# ── OpenAPI helpers ────────────────────────────────────────────────────────────────

def resolve(doc: dict, schema, depth: int = 0):
    """Follow local $ref pointers."""
    while isinstance(schema, dict) and "$ref" in schema and depth < 20:
        ref = schema["$ref"]
        if not ref.startswith("#/"):
            return {}
        node = doc
        for part in ref[2:].split("/"):
            node = node.get(part.replace("~1", "/").replace("~0", "~"), {}) if isinstance(node, dict) else {}
        schema, depth = node, depth + 1
    return schema if isinstance(schema, dict) else {}


def _json_schema(doc, content: dict):
    if not isinstance(content, dict):
        return None
    for ctype, body in content.items():
        if "json" in ctype and isinstance(body, dict):
            return body.get("schema"), body.get("example")
    return None


def operations(doc: dict) -> List[dict]:
    """Every operation in the document, flattened."""
    out = []
    global_sec = doc.get("security") or []
    for path, item in (doc.get("paths") or {}).items():
        if not isinstance(item, dict):
            continue
        for method, op in item.items():
            if method.lower() not in METHODS or not isinstance(op, dict):
                continue
            sec = op.get("security", global_sec)
            responses = {}
            for status, r in (op.get("responses") or {}).items():
                r = resolve(doc, r)
                js = _json_schema(doc, r.get("content"))
                responses[str(status)] = {"schema": js[0] if js else None, "example": js[1] if js else None}
            rb = resolve(doc, op.get("requestBody") or {})
            js = _json_schema(doc, rb.get("content"))
            out.append({"method": method.upper(), "path": path, "id": op.get("operationId") or "",
                        "summary": op.get("summary") or "", "secured": bool(sec), "responses": responses,
                        "request_schema": js[0] if js else None, "request_example": js[1] if js else None})
    return out


def path_regex(template: str):
    parts = re.split(r"(\{[^}/]+\})", template.rstrip("/") or "/")
    rx = "".join("[^/]+" if p.startswith("{") else re.escape(p) for p in parts)
    return re.compile("^" + rx + "/?$")


def match_operation(doc: dict, method: str, url_path: str) -> Optional[dict]:
    url_path = url_path.split("?", 1)[0]
    base = _base_path(doc)
    candidates = [url_path]
    if base and url_path.startswith(base):
        candidates.append(url_path[len(base):] or "/")
    best = None
    for op in operations(doc):
        if op["method"] != method.upper():
            continue
        for c in candidates:
            if path_regex(op["path"]).match(c):
                if "{" not in op["path"]:
                    return op                     # a literal path beats a templated one
                best = best or op
    return best


def _base_path(doc: dict) -> str:
    servers = doc.get("servers") or []
    if servers and isinstance(servers[0], dict):
        m = re.match(r"^(?:https?://[^/]+)?(/.*)?$", str(servers[0].get("url", "")))
        if m and m.group(1) and m.group(1) != "/":
            return m.group(1).rstrip("/")
    return ""


def route_digest(doc: dict, limit: int = 2500) -> str:
    """Compact route table for a prompt (the full file stays readable with read_file)."""
    lines = []
    for op in operations(doc):
        req = _fields(doc, op["request_schema"])
        res = []
        for status, r in sorted(op["responses"].items()):
            f = _fields(doc, r["schema"])
            res.append(f"{status}" + (f" {{{f}}}" if f else ""))
        lines.append(f"{op['method']} {op['path']}" + ("  [auth]" if op["secured"] else "")
                     + (f"  body {{{req}}}" if req else "") + "  ->  " + " | ".join(res))
    text = "\n".join(lines)
    return text if len(text) <= limit else text[:limit] + "\n... (read contracts/openapi.json for the rest)"


def _fields(doc, schema) -> str:
    s = resolve(doc, schema or {})
    if s.get("type") == "array":
        inner = _fields(doc, s.get("items"))
        return f"[{inner}]" if inner else "[]"
    props = s.get("properties") or {}
    req = set(s.get("required") or [])
    return ", ".join(f"{k}{'' if k in req else '?'}: {resolve(doc, v).get('type', 'any')}" for k, v in props.items())


def example_for(doc: dict, schema, depth: int = 0):
    """A plausible value for a schema (mock server, generated requests)."""
    s = resolve(doc, schema or {})
    if "example" in s:
        return s["example"]
    if s.get("enum"):
        return s["enum"][0]
    for key in ("oneOf", "anyOf", "allOf"):
        if s.get(key):
            return example_for(doc, s[key][0], depth + 1)
    t = s.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "string")
    if t == "object" or "properties" in s:
        if depth > 6:
            return {}
        return {k: example_for(doc, v, depth + 1) for k, v in (s.get("properties") or {}).items()}
    if t == "array":
        return [example_for(doc, s.get("items"), depth + 1)] if depth < 6 else []
    if t == "integer":
        return 1
    if t == "number":
        return 1.0
    if t == "boolean":
        return True
    fmt = s.get("format", "")
    if fmt == "email":
        return "user@example.com"
    if fmt in ("date-time", "datetime"):
        return "2026-01-01T00:00:00Z"
    return "string"


# ── JSON-Schema subset validator ─────────────────────────────────────────────────────

_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "object": dict,
          "array": list, "null": type(None)}


def validate_value(doc: dict, schema, value, where: str = "$", errors=None, depth: int = 0) -> List[str]:
    """Errors found validating `value` against `schema` (type, required, properties, items, enum,
    oneOf / anyOf / allOf, nullable). Empty list = valid."""
    errors = [] if errors is None else errors
    if depth > 25 or len(errors) > 12:
        return errors
    s = resolve(doc, schema or {})
    if not s:
        return errors
    if value is None and (s.get("nullable") or (isinstance(s.get("type"), list) and "null" in s["type"])):
        return errors
    for key in ("allOf",):
        for sub in s.get(key) or []:
            validate_value(doc, sub, value, where, errors, depth + 1)
    for key in ("oneOf", "anyOf"):
        subs = s.get(key) or []
        if subs and not any(not validate_value(doc, sub, value, where, [], depth + 1) for sub in subs):
            errors.append(f"{where}: matches none of the {key} alternatives")
    t = s.get("type")
    types = t if isinstance(t, list) else ([t] if t else [])
    if types:
        ok = False
        for name in types:
            py = _TYPES.get(name)
            if py is None:
                ok = True
            elif isinstance(value, py) and not (name in ("integer", "number") and isinstance(value, bool)):
                ok = True
        if not ok:
            errors.append(f"{where}: expected {'/'.join(types)}, got {type(value).__name__}")
            return errors
    if "enum" in s and value not in s["enum"]:
        errors.append(f"{where}: {value!r} is not one of {s['enum']}")
    if isinstance(value, dict):
        for req in s.get("required") or []:
            if req not in value:
                errors.append(f"{where}: missing required field '{req}'")
        for k, sub in (s.get("properties") or {}).items():
            if k in value:
                validate_value(doc, sub, value[k], f"{where}.{k}", errors, depth + 1)
    if isinstance(value, list) and s.get("items"):
        for i, item in enumerate(value[:20]):
            validate_value(doc, s["items"], item, f"{where}[{i}]", errors, depth + 1)
    return errors


# ── check files ─────────────────────────────────────────────────────────────────────

def check_template_path(path: str) -> str:
    """'/notes/{{note_id}}' -> '/notes/x' so it can be matched against an OpenAPI path template."""
    return re.sub(r"\{\{[^}]+\}\}", "x", path)


def api_checks(doc_checks) -> List[dict]:
    checks = doc_checks.get("checks") if isinstance(doc_checks, dict) else doc_checks
    if not isinstance(checks, list):
        raise ContractError('api_checks.json must be {"checks": [...]}')
    out = []
    for i, c in enumerate(checks):
        if not isinstance(c, dict) or not c.get("method") or not c.get("path"):
            raise ContractError(f"api_checks[{i}] needs method and path")
        st = c.get("expect_status")
        st = [st] if isinstance(st, int) else st
        if not isinstance(st, list) or not st or not all(isinstance(x, int) for x in st):
            raise ContractError(f"api_checks[{i}] needs expect_status (a number or a list of numbers)")
        out.append({"name": str(c.get("name") or f"check {i + 1}"), "method": str(c["method"]).upper(),
                    "path": str(c["path"]), "headers": dict(c.get("headers") or {}),
                    "auth": str(c.get("auth") or ""), "json": c.get("json"), "expect_status": st,
                    "save": dict(c.get("save") or {}), "expect_contains": dict(c.get("expect_contains") or {})})
    return out


UI_ACTIONS = ("goto", "fill", "click", "expect_text", "expect_visible", "expect_hidden", "wait_for", "press")


def ui_checks(doc) -> dict:
    if not isinstance(doc, dict):
        raise ContractError("ui_checks.json must be an object")
    flows = []
    for i, f in enumerate(doc.get("flows") or []):
        steps = []
        for j, s in enumerate(f.get("steps") or []):
            if not isinstance(s, dict) or s.get("action") not in UI_ACTIONS:
                raise ContractError(f"ui_checks flows[{i}].steps[{j}].action must be one of {', '.join(UI_ACTIONS)}")
            steps.append(dict(s))
        if not steps:
            raise ContractError(f"ui_checks flows[{i}] has no steps")
        flows.append({"name": str(f.get("name") or f"flow {i + 1}"), "steps": steps})
    viewports = [v for v in (doc.get("viewports") or [[1280, 800], [390, 844]])
                 if isinstance(v, list) and len(v) == 2]
    return {"start_path": str(doc.get("start_path") or "/"),
            "required_selectors": [str(x) for x in (doc.get("required_selectors") or [])],
            "flows": flows, "viewports": viewports}


def service(runtime: dict, role: str) -> dict:
    return dict((runtime.get("services") or {}).get(role) or {})


def validate_contracts(contracts_dir, need_api: bool = True, need_ui: bool = False,
                       need_cli: bool = False) -> Tuple[List[str], List[dict]]:
    """(problems, per-operation rows). No problems = the contract set is internally consistent."""
    d = Path(contracts_dir)
    problems, rows = [], []
    try:
        runtime = load(d / "runtime.json")
        if not isinstance(runtime.get("services"), dict) or not runtime["services"]:
            problems.append('runtime.json needs a "services" object')
    except ContractError as e:
        runtime = {}
        problems.append(str(e))
    if need_api:
        try:
            doc = load(d / "openapi.json")
            ops = operations(doc)
            if not ops:
                problems.append("openapi.json defines no operations under paths")
            checks = api_checks(load(d / "api_checks.json"))
            be = service(runtime, "backend")
            for field in ("start", "health"):
                if not be.get(field):
                    problems.append(f'runtime.json services.backend needs "{field}"')
            for op in ops:
                hits = [c for c in checks if c["method"] == op["method"]
                        and path_regex(op["path"]).match(check_template_path(c["path"]).split("?")[0])]
                ok2xx = any(any(200 <= s < 300 for s in c["expect_status"]) for c in hits)
                rows.append({"name": f"{op['method']} {op['path']}", "ok": bool(hits) and ok2xx,
                             "detail": "" if hits and ok2xx else
                             ("no check in api_checks.json" if not hits else "no check expects a 2xx")})
                if not hits:
                    problems.append(f"{op['method']} {op['path']} is not covered by any check in api_checks.json")
                elif not ok2xx:
                    problems.append(f"{op['method']} {op['path']} has no success-case check (2xx)")
                if not any(str(s).startswith("2") for s in op["responses"]):
                    problems.append(f"{op['method']} {op['path']} documents no 2xx response")
            for c in checks:
                if not match_operation(doc, c["method"], check_template_path(c["path"])):
                    problems.append(f"check '{c['name']}' calls {c['method']} {c['path']}, which is not in openapi.json")
        except ContractError as e:
            problems.append(str(e))
    if need_ui:
        try:
            ui = ui_checks(load(d / "ui_checks.json"))
            if not ui["flows"]:
                problems.append("ui_checks.json needs at least one flow")
            fe = service(runtime, "frontend")
            if fe.get("served_by") not in ("backend", "gateway"):
                problems.append('runtime.json services.frontend.served_by must be "backend" or "gateway"')
            if not fe.get("dir"):
                problems.append('runtime.json services.frontend needs "dir" (the folder to serve)')
        except ContractError as e:
            problems.append(str(e))
    if need_cli:
        try:
            cases = (load(d / "cli_checks.json").get("cases") or [])
            if not cases:
                problems.append("cli_checks.json needs at least one case")
            for i, c in enumerate(cases):
                if not c.get("cmd"):
                    problems.append(f"cli_checks cases[{i}] needs cmd")
        except ContractError as e:
            problems.append(str(e))
    return problems, rows


def digest(contracts_dir, limit: int = 3500) -> str:
    """What an agent needs to know about the contracts, compactly."""
    d = Path(contracts_dir)
    parts = [f"Contracts version {version(d)} (folder contracts/; read-only for you)."]
    try:
        doc = load(d / "openapi.json")
        parts.append("API (contracts/openapi.json):\n" + route_digest(doc))
    except ContractError:
        pass
    rt = load_optional(d / "runtime.json") if (d / "runtime.json").is_file() else None
    if rt:
        parts.append("Runtime (contracts/runtime.json):\n" + json.dumps(rt.get("services", {}), indent=1)[:900])
    try:
        ui = ui_checks(load(d / "ui_checks.json"))
        sel = ", ".join(ui["required_selectors"][:30])
        flows = "; ".join(f["name"] for f in ui["flows"])
        parts.append(f"UI contract (contracts/ui_checks.json): start {ui['start_path']}; "
                     f"required selectors: {sel or 'none'}; flows: {flows}")
    except ContractError:
        pass
    text = "\n\n".join(parts)
    return text if len(text) <= limit else text[:limit] + "\n... (trimmed)"
