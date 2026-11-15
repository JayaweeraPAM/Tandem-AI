"""Validators against a real running server and a real browser (notes-app fixture).
Run: python tests/test_orch_validators.py"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from orchestrator import contracts, procs, validators  # noqa: E402
from orchestrator.validators import VCtx  # noqa: E402

FIX = Path(__file__).parent / "fixtures" / "notes_app"
BACKEND = {"id": "backend", "role": "backend", "kind": "coder", "owned_paths": ["backend/"], "outputs": ["backend/server.py"]}
FRONTEND = {"id": "frontend", "role": "frontend", "kind": "coder", "owned_paths": ["frontend/"], "outputs": []}
ARCH = {"id": "architect", "role": "architect", "kind": "structured", "owned_paths": ["contracts/"], "outputs": []}
GC = ["contracts/openapi.json", "contracts/api_checks.json", "contracts/ui_checks.json", "contracts/runtime.json"]


def project():
    root = Path(tempfile.mkdtemp()) / "p"
    shutil.copytree(FIX, root)
    return root


def ctx(root, agent, mode="real", changed=()):
    return VCtx(agent=agent, root=root, mode=mode, changed=list(changed), graph_contracts=GC,
                reports_dir=root / ".reports")


def edit(path, old, new):
    s = path.read_text(encoding="utf-8")
    assert old in s, old
    path.write_text(s.replace(old, new, 1), encoding="utf-8")


def failed(rep):
    return [c for c in rep["checks"] if not c["ok"]]


# ── contracts ───────────────────────────────────────────────────────────────────
root = project()
rep = validators.run("contracts", ctx(root, ARCH))
assert rep["passed"], rep["evidence"]
assert len(rep["checks"]) == 6 and all(c["ok"] for c in rep["checks"])               # 6 operations, all covered
doc = contracts.load(root / "contracts" / "openapi.json")
assert contracts.match_operation(doc, "DELETE", "/notes/42")["id"] == "deleteNote"
assert contracts.match_operation(doc, "GET", "/nope") is None
assert "DELETE /notes/{id}  [auth]" in contracts.route_digest(doc)
assert contracts.validate_value(doc, {"$ref": "#/components/schemas/Note"}, {"id": 1, "title": "t", "body": "b"}) == []
errs = contracts.validate_value(doc, {"$ref": "#/components/schemas/Note"}, {"id": "1", "title": "t"})
assert any("expected integer" in e for e in errs) and any("missing required field 'body'" in e for e in errs)
assert contracts.example_for(doc, {"$ref": "#/components/schemas/Token"}) == {"token": "string"}
# a contract whose checks skip a route is rejected
r2 = project()
checks = json.loads((r2 / "contracts/api_checks.json").read_text())
checks["checks"] = [c for c in checks["checks"] if c["method"] != "DELETE"]
(r2 / "contracts/api_checks.json").write_text(json.dumps(checks))
rep = validators.run("contracts", ctx(r2, ARCH))
assert not rep["passed"] and "DELETE /notes/{id} is not covered" in rep["evidence"]
print("contracts validator ok")

# ── http_api: a correct backend passes with a per-endpoint table ──────────────────────
rep = validators.run("http_api", ctx(root, BACKEND))
assert rep["passed"], rep["evidence"]
names = [c["name"] for c in rep["checks"]]
assert "delete note" in names and "auth required: DELETE /notes/{id}" in names and len(rep["checks"]) == 15
assert rep["commands"][-1]["role"] == "server" and "ok  DELETE" in rep["evidence"]
assert procs.alive_count() == 0                                                       # server stopped cleanly

# ── http_api: real defects are caught, with evidence ──────────────────────────────────
# 1. a route in the contract that the server does not implement (hallucinated / missing route)
r = project()
edit(r / "backend/server.py", 'if path.startswith("/notes/"):', 'if path.startswith("/removed-notes/"):')
rep = validators.run("http_api", ctx(r, BACKEND))
f = failed(rep)
assert not rep["passed"] and any(c["name"] == "delete note" and c["actual"] == 404 for c in f), f
# 2. response body drifts from the schema (id returned as a string)
r = project()
edit(r / "backend/server.py", 'return self.send_json(201, {"id": note["id"], "title"',
     'return self.send_json(201, {"id": str(note["id"]), "title"')
rep = validators.run("http_api", ctx(r, BACKEND))
f = failed(rep)
assert any(c["name"] == "create note" and "expected integer, got str" in c["detail"] for c in f), f
assert any("match the schemas" in s for s in rep["suggested_fixes"])
# 3. wrong status code
r = project()
edit(r / "backend/server.py", "return self.send_json(204)", 'return self.send_json(200, {"error": "deleted"})')
rep = validators.run("http_api", ctx(r, BACKEND))
assert any(c["name"] == "delete note" and c["expected"] == "204" and c["actual"] == 200 for c in failed(rep))
# 4. a secured route that answers without credentials
r = project()
edit(r / "backend/server.py", '''            uid = self.user_id()
            if uid is None:
                return self.send_json(401, {"error": "unauthorized"})
            notes = [''', '''            uid = self.user_id()
            notes = [''')
rep = validators.run("http_api", ctx(r, BACKEND))
f = failed(rep)
assert [c["name"] for c in f] == ["auth required: GET /notes"] and f[0]["actual"] == 200, f
# 5. the server crashes on start: evidence carries its output
r = project()
(r / "backend/server.py").write_text("import nonexistent_module_xyz\n")
rep = validators.run("http_api", ctx(r, BACKEND))
assert not rep["passed"] and "did not start" in rep["evidence"] and "nonexistent_module_xyz" in rep["evidence"]
# 6. the server ignores $PORT (port conflict class): reported, not hung
r = project()
edit(r / "backend/server.py", 'port = int(os.environ.get("PORT") or 8000)', "port = 1")
rep = validators.run("http_api", ctx(r, BACKEND))
assert not rep["passed"] and "did not start" in rep["evidence"]
assert procs.alive_count() == 0
print("http_api validator ok")

# ── files ───────────────────────────────────────────────────────────────────────────
r = project()
(r / "backend/empty.py").write_text("   \n")
(r / "backend/stub.py").write_text("def f():\n    # rest of the code\n    pass\n")
rep = validators.run("files", ctx(r, BACKEND, changed=["backend/server.py", "backend/empty.py", "backend/stub.py",
                                                       "frontend/app.js"]))
f = {c["name"]: c["detail"] for c in failed(rep)}
assert set(f) == {"backend/empty.py", "backend/stub.py"} and "empty" in f["backend/empty.py"] \
    and "placeholder" in f["backend/stub.py"], f
rep = validators.run("files", ctx(r, BACKEND, changed=[]))
assert not rep["passed"] and "nothing was written" in rep["evidence"]
print("files validator ok")

# ── ui_smoke: real backend, real browser, full flow ──────────────────────────────────────
rep = validators.run("ui_smoke", ctx(root, FRONTEND))
assert rep["passed"], rep["evidence"]
names = [c["name"] for c in rep["checks"]]
assert any("expect_hidden" in n for n in names) and "no console or page errors" in names
assert "UI call POST /signup is in the contract" in names and "UI call DELETE /notes/1 is in the contract" in names
assert "page loads at 390x844" in names and "no horizontal scroll at 390x844" in names
shots = sorted(p.name for p in (root / ".reports" / "shots").glob("*.png"))
assert shots == ["frontend-1280x800.png", "frontend-390x844.png"], shots
assert procs.alive_count() == 0

# mock mode: no backend yet, the page is checked against the contract mock; flows are skipped
r = project()
shutil.rmtree(r / "backend")
rep = validators.run("ui_smoke", ctx(r, FRONTEND, mode="mock"))
assert rep["passed"] and rep["mode"] == "mock", rep["evidence"]
assert any(c["name"] == "flows" and "skipped in mock mode" in c["detail"] for c in rep["checks"])

# defects: missing selector, JavaScript error, call outside the contract, broken flow
r = project()
edit(r / "frontend/index.html", 'data-testid="login-submit"', 'data-testid="login-button"')
rep = validators.run("ui_smoke", ctx(r, FRONTEND))
f = [c["name"] for c in failed(rep)]
assert "required selector [data-testid=login-submit]" in f and any("click" in n for n in f), f
r = project()
edit(r / "frontend/app.js", "show(false);\n})();", "show(false);\n  undefinedFunctionCall();\n})();")
rep = validators.run("ui_smoke", ctx(r, FRONTEND))
f = failed(rep)
assert any(c["name"] == "no console or page errors" and "undefinedFunctionCall" in c["detail"] for c in f), f
r = project()
edit(r / "frontend/app.js", "api('GET', '/notes')", "api('GET', '/api/v2/notes')")
rep = validators.run("ui_smoke", ctx(r, FRONTEND))
f = [c["name"] for c in failed(rep)]
assert "UI call GET /api/v2/notes is in the contract" in f, f
assert procs.alive_count() == 0
print("ui_smoke validator ok")

# ── cli_golden + command + build (no commands configured = pass, clearly marked) ─────────────
r = Path(tempfile.mkdtemp())
(r / "contracts").mkdir()
(r / "tool.py").write_text("import sys\nprint('sum=' + str(sum(int(x) for x in sys.argv[1:])))\nprint('accuracy=0.91')\n")
(r / "contracts/runtime.json").write_text(json.dumps({"services": {"cli": {}}, "commands": {"cli": ["python tool.py 1 2"]}}))
(r / "contracts/cli_checks.json").write_text(json.dumps({"cases": [
    {"name": "adds", "cmd": "python tool.py 2 3", "expect_exit": 0, "expect_stdout_contains": ["sum=5"],
     "metric": {"regex": "accuracy=([0-9.]+)", "min": 0.9}},
    {"name": "bad args fail", "cmd": "python tool.py x", "expect_exit": 1},
    {"name": "threshold", "cmd": "python tool.py 1", "metric": {"regex": "accuracy=([0-9.]+)", "min": 0.95}}]}))
CLI = {"id": "cli", "role": "cli", "kind": "coder", "owned_paths": ["./"], "outputs": []}
rep = validators.run("cli_golden", ctx(r, CLI))
assert [c["ok"] for c in rep["checks"]] == [True, True, False] and "below the minimum" in rep["checks"][2]["detail"]
assert validators.run("command", ctx(r, CLI))["passed"]
b = validators.run("build", ctx(r, CLI))
assert b["passed"] and b["skipped"] == "no build commands configured"
bad = validators.run("nonexistent", ctx(r, CLI))
assert not bad["passed"]
line = validators.summary_line(rep)
assert line == "cli_golden: FAIL (2/3 checks)", line
assert "VALIDATOR cli_golden FAILED" in validators.evidence_for_agent([rep])
print("cli / command / build validators ok")
print("orchestrator validator tests passed")
