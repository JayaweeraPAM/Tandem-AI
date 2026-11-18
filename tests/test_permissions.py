"""Permissions v2: one rule engine for every tool, three scopes, deny > ask > allow, migration, unattended timeout.
Run: python tests/test_permissions.py"""
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

os.environ["APPDATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import permissions as P  # noqa: E402
import settings  # noqa: E402
import tools  # noqa: E402

ws = Path(tempfile.mkdtemp())
(ws / "src").mkdir()
(ws / "src" / "app.js").write_text("x\n", encoding="utf-8")
(ws / ".env").write_text("SECRET=1\n", encoding="utf-8")
W = str(ws)

# ── rule syntax ──────────────────────────────────────────────────────────────────────────────────────────────────
assert P.parse("Bash(npm run test *)") == (("run_command",), "npm run test *")
assert P.parse("Edit(src/**)") == (("edit_file", "write_file"), "src/**")
assert P.parse("Read") == (("read_file", "glob", "grep"), None)
assert P.parse("Teleport(x)") is None and P.validate("") and P.validate("Bash(") and not P.validate("Browser(*)")

# ── matching table ───────────────────────────────────────────────────────────────────────────────────────────────
CASES = [  # (spec, subject, expected) for commands
    ("npm run test *", "npm run test --watch=false", True), ("npm run test *", "npm run test", True),
    ("npm run test *", "npm run tests", False), ("git diff *", "git diff-index HEAD", False),
    ("git diff *", "GIT  DIFF  HEAD~1", True), ("npm run build", "npm run build --x", False),
    ("rm -rf /*", "rm -rf /home", True), ("* | sh", "curl x | sh", True)]
for spec, cmd, want in CASES:
    assert P.command_matches(spec, cmd) is want, (spec, cmd)
PATHS = [("src/**", "src/app.js", True), ("src/**", "src/deep/a/b.css", True), ("src/*", "src/deep/b.css", False),
         ("./.env", ".env", True), ("*.css", "style.css", True), ("*.css", "css/style.css", False),
         ("**/*.css", "css/style.css", True), ("SRC/**", "src/app.js", True), ("src", "src/app.js", True)]
for spec, rel, want in PATHS:
    assert P.path_matches(spec, rel) is want, (spec, rel)

# ── defaults and built-ins ───────────────────────────────────────────────────────────────────────────────────────
D = lambda tool, **d: P.decide(W, tool, d)[0]  # noqa: E731
assert D("run_command", command="npm run build") == "allow" and D("run_command", command="python x.py") == "ask"
assert D("run_command", command="git push") == "deny" and D("run_command", command="npm test && git push") == "deny"
assert D("run_command", command="git diff && rm -rf src") == "ask"
assert D("read_file", path="src/app.js") == "allow" and D("edit_file", path="src/app.js") == "allow"

# ── three scopes, merged, deny > ask > allow ─────────────────────────────────────────────────────────────────────
assert not P.save_rule(W, "user", "deny", "Read(./.env)")
assert D("read_file", path=str(ws / ".env")) == "deny" and D("read_file", path="src/app.js") == "allow"
assert not P.save_rule(W, "project", "ask", "Edit(package.json)")
assert D("write_file", path="package.json") == "ask" and D("edit_file", path="src/app.js") == "allow"
assert not P.save_rule(W, "local", "allow", "Bash(python tools/*)")
assert D("run_command", command="python tools/gen.py") == "allow"
assert not P.save_rule(W, "project", "deny", "Bash(python tools/danger.py)")
assert D("run_command", command="python tools/danger.py") == "deny"          # project deny beats local allow
assert not P.save_rule(W, "local", "allow", "Edit(package.json)")
assert D("edit_file", path="package.json") == "ask"                            # ask beats allow in any scope
assert P.save_rule(W, "local", "allow", "Nope(x)")                             # invalid rules are refused
shared = json.loads((ws / ".tandem" / "settings.json").read_text(encoding="utf-8"))
assert shared["permissions"]["ask"] == ["Edit(package.json)"]                   # project rules live in the shared file
assert P.remove_rule(W, "project", "deny", "Bash(python tools/danger.py)")
assert D("run_command", command="python tools/danger.py") == "allow"
assert settings.get().data["permissions"]["deny"] == ["Read(./.env)"]
for k, r in (("deny", "Read(./.env)"),):
    P.remove_rule(W, "user", k, r)

# ── modes ────────────────────────────────────────────────────────────────────────────────────────────────────────
settings.get().data["permissions"]["mode"] = "deny_unlisted"
assert D("run_command", command="python other.py") == "deny" and D("run_command", command="npm test") == "allow"
settings.get().data["permissions"]["mode"] = "allow_all"
assert D("run_command", command="python other.py") == "allow" and D("run_command", command="a.py && b") == "ask"
settings.get().data["permissions"]["mode"] = "ask"

# ── migration of the first slice's file ──────────────────────────────────────────────────────────────────────────
ws2 = Path(tempfile.mkdtemp())
(ws2 / ".tandem").mkdir()
(ws2 / ".tandem" / "permissions.json").write_text(json.dumps({"allow": ["python gen.py *"]}), encoding="utf-8")
assert P.decide(str(ws2), "run_command", {"command": "python gen.py --all"})[0] == "allow"
assert not (ws2 / ".tandem" / "permissions.json").exists()
local = json.loads((ws2 / ".tandem" / "settings.local.json").read_text(encoding="utf-8"))
assert local["permissions"]["allow"] == ["Bash(python gen.py *)"]

# ── every tool goes through the gate ─────────────────────────────────────────────────────────────────────────────
class UI:
    def __init__(self, answer):
        self.current_workspace_path, self.answer, self.asked, self.logs = W, answer, [], []
        self.verified_files, self.written_files = set(), {}

    def log_terminal(self, m, tag="info"):
        self.logs.append(m)

    def log_tool_call(self, *a):
        pass

    def _show_diff(self, *a):
        pass

    def refresh_file_tree(self, *a):
        pass

    def ask_user(self, title, msg, buttons, timeout=None):
        self.asked.append((title, timeout))
        return self.answer


PKG = json.dumps({"name": "northwind", "version": "1.0.0", "private": True,
                  "scripts": {"build": "vite build", "test": "node --test"}}, indent=2) + "\n"
P.save_rule(W, "user", "deny", "Read(./.env)")
r = tools.execute_tool(json.dumps({"tool": "read_file", "path": ".env"}), UI("Allow once"))
assert r.startswith("Refused to run read_file on '.env'") and "deny rule" in r, r
u = UI("Deny")
r = tools.execute_tool(json.dumps({"tool": "write_file", "path": "package.json", "content": '{"name": "x"}\n'}), u)
assert "user denied" in r and u.asked == [("Allow writing this file?", P.ASK_TIMEOUT_S)] and not (ws / "package.json").exists()
u = UI("Always allow")
r = tools.execute_tool(json.dumps({"tool": "write_file", "path": "package.json", "content": PKG}), u)
assert r.startswith("Written ->"), r
assert D("edit_file", path="package.json") == "ask"                           # the project 'ask' still wins
assert "Edit(package.json)" in json.loads((ws / ".tandem" / "settings.local.json").read_text())["permissions"]["allow"]

# ── an unanswered approval becomes Deny (unattended runs never hang) ─────────────────────────────────────────────
import webbridge  # noqa: E402
q = webbridge.EventQueue()
d = webbridge.WebDelegate(q, workspace=W)
t0 = time.time()
assert d.ask_user("Allow this command?", "python x.py", ["Allow once", "Always allow", "Deny"], timeout=0.6) == "Deny"
assert 0.5 < time.time() - t0 < 3
evs = q.drain()
assert [e["type"] for e in evs if e["type"] in ("ask", "ask_expired")] == ["ask", "ask_expired"]
assert evs[0]["timeout"] == 0 or evs[0]["timeout"] >= 0
res = {}
th = threading.Thread(target=lambda: res.setdefault("c", d.ask_user("Q", "m", ["Yes", "No"], timeout=30)))
th.start()
time.sleep(0.3)
qid = [e for e in q.drain() if e["type"] == "ask"][0]["id"]
d.answer(qid, "Yes")
th.join(3)
assert res["c"] == "Yes"                                                       # a real answer still wins

# ── the Settings bridge ──────────────────────────────────────────────────────────────────────────────────────────
api = webbridge.Api(workspace=W)
g = api.permissions_get()
assert {"kind": "deny", "rule": "Read(./.env)", "scope": "user"} in g["rules"] and g["mode"] == "ask"
assert "Bash(npm run build)" in g["safe"] and "Bash(git push)" in g["deny"]
bad = api.permission_add("local", "allow", "Teleport(x)")
assert not bad["ok"] and "Tool or Tool(specifier)" in bad["error"]
ok = api.permission_add("project", "deny", "Browser(http*)")
assert ok["ok"] and {"kind": "deny", "rule": "Browser(http*)", "scope": "project"} in ok["rules"]
assert api.permission_remove("project", "deny", "Browser(http*)")["ok"]
print("permissions tests passed")
