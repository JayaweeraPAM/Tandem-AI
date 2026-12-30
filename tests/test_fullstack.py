"""Full-stack builds: detection, the files Tandem writes, secrets, the server checks and the subagent cards.

No npm install and no database: the server under test is a small node:http script behind `npm start`.
Run: python tests/test_fullstack.py
"""
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from coding_engine import app_check, cli, completeness, policy  # noqa: E402
from coding_engine import fullstack as F  # noqa: E402
from coding_engine.monitor_bridge import MonitorBridge  # noqa: E402

INFO = {"db": "mongodb", "auth": True, "frontend": "react", "host": "render"}
SERVER = """import http from 'node:http';
import { config } from './config.js';
http.createServer((req, res) => {
  const json = (c, o) => { res.writeHead(c, { 'Content-Type': 'application/json' }); res.end(JSON.stringify(o)); };
  if (req.url === '/api/health') return json(200, { ok: true, db: 'disconnected' });
  if (req.url.startsWith('/api/')) return json(req.method === 'POST' ? 400 : 404, { error: 'Not found' });
  res.writeHead(200, { 'Content-Type': 'text/html' });
  res.end('<!doctype html><title>x</title><body><h1>Task desk, a place for your tasks</h1></body>');
}).listen(config.port);
"""
CONFIG = """export const config = { port: Number(process.env.PORT) || 5000, mongo: process.env.MONGODB_URI,
  jwt: process.env['JWT_SECRET'], stripe: process.env.STRIPE_SECRET_KEY };
"""


def project(**files):
    ws = Path(tempfile.mkdtemp(prefix="tandem-full-"))
    base = {"package.json": json.dumps({"name": "Task Desk", "type": "module", "scripts": {"start": "node server/index.js"},
                                        "dependencies": {"express": "^5", "mongoose": "^8"}}),
            "server/index.js": SERVER, "server/config.js": CONFIG, "README.md": "# x",
            "src/api/client.js": "export const load = () => fetch('/api/tasks');\n"}
    base.update({k.replace("__", "/"): v for k, v in files.items()})
    for name, text in base.items():
        p = ws / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    (ws / "node_modules").mkdir()
    return ws


def test_detects_only_builds_that_need_a_server():
    yes = {"Build a MERN store": ("react", "render"), "REST API only for books with express.js on railway": ("none", "railway"),
           "Todo app with plain HTML and a Node + Express backend": ("static", "render"),
           "Chat app, full-stack, Mongo Atlas, deploy to Vercel": ("react", "vercel")}
    for goal, (front, host) in yes.items():
        d = F.detect(goal)
        assert d and (d["frontend"], d["host"], d["db"]) == (front, host, "mongodb"), (goal, d)
    for goal in ("A portfolio for a backend developer", "coffee site, HTML CSS JS", "Django app with MongoDB",
                 "React dashboard, no backend, mock data", "express delivery company landing page"):
        assert F.detect(goal) is None, goal
    assert F.detect("a habit tracker", goal_type=F.GOAL_TYPE)["db"] == "mongodb"
    assert F.detect("the MERN login is broken", goal_type="Fix bug") is None
    assert F.detect("a habit tracker", F.mode_hint("a habit tracker", "blue", F.GOAL_TYPE))
    assert F.mode_hint("a habit tracker", "blue", "Web Design") == "blue"
    assert F.mode_hint("a Django blog", "", F.GOAL_TYPE) == ""
    import agent_core
    assert agent_core.detect_stack("Build a MERN store") == "framework"
    assert agent_core.detect_stack("coffee site in plain HTML") == "static"
    assert not agent_core._is_visual("Write code", "Build a REST API only with express.js and mongodb")


def test_a_connection_string_in_the_request_goes_to_env_only():
    ws = Path(tempfile.mkdtemp())
    uri = "mongodb+srv://bob:hunter22@c0.x.mongodb.net/shop"
    text, vals = F.take_secrets(f"MERN shop, use {uri}.")
    assert "hunter22" not in text and vals == {"MONGODB_URI": uri}
    (ws / ".env").write_text("A=1\nMONGODB_URI=old\n")
    F.write_env(ws, vals)
    assert (ws / ".env").read_text() == f"A=1\nMONGODB_URI={uri}\n" and ".env" in (ws / ".gitignore").read_text()
    same = "use mongodb+srv://<user>:<password>@cluster"
    assert F.take_secrets(same) == (same, {})
    import redact
    assert "hunter22" not in redact.redact(f"failed: {uri}")


def test_finalize_writes_env_gitignore_and_hosting_without_replacing_anything():
    ws = project()
    (ws / ".gitignore").write_text("node_modules\nmine.txt\n")
    (ws / "Dockerfile").write_text("FROM mine\n")
    F.finalize(ws, INFO)
    ig = (ws / ".gitignore").read_text().splitlines()
    assert "mine.txt" in ig and ".env" in ig and ig.count("node_modules") == 1 and "node_modules/" not in ig
    env, ex = F.read_env(ws / ".env"), F.read_env(ws / ".env.example")
    assert set(env) == set(ex) == {"PORT", "MONGODB_URI", "JWT_SECRET", "STRIPE_SECRET_KEY"}
    assert len(env["JWT_SECRET"]) == 64 and ex["JWT_SECRET"] == "" and env["STRIPE_SECRET_KEY"] == ""
    y = (ws / "render.yaml").read_text()
    assert "healthCheckPath: /api/health" in y and "key: MONGODB_URI\n        sync: false" in y and env["JWT_SECRET"] not in y
    assert (ws / "Dockerfile").read_text() == "FROM mine\n"
    secret = env["JWT_SECRET"]
    assert F.finalize(ws, INFO) == [] and F.read_env(ws / ".env")["JWT_SECRET"] == secret     # nothing changes twice


def test_vercel_gets_the_app_as_a_function():
    ws = project(**{"server/app.js": "export default 1\n"})
    F.finalize(ws, {**INFO, "host": "vercel"})
    assert "server/app.js" in (ws / "api/index.js").read_text() and not (ws / "render.yaml").exists()
    assert json.loads((ws / "vercel.json").read_text())["rewrites"][0]["source"] == "/api/(.*)"


def test_static_findings_name_real_problems_and_pass_a_good_project():
    assert F.static_findings(project(), INFO) == []
    bad = project(**{
        "server/config.js": "export const uri='mongodb+srv://a:S3cret99@c.mongodb.net/x'; const s = process.env.JWT_SECRET || 'dev';",
        "src/api/client.js": "const k = import.meta.env.VITE_MONGO_URI; export const items = [1];",
        "package.json": json.dumps({"type": "module", "devDependencies": {"express": "^5"}, "scripts": {}})})
    text = "\n".join(F.static_findings(bad, INFO))
    for part in ("connection string with a password", "falls back to a fixed value", "VITE_MONGO_URI", "neither mongoose",
                 'no "start" script', "must be in dependencies", "no page calls the API"):
        assert part in text, (part, text)
    assert "S3cret99" not in text


def test_smoke_starts_the_server_and_reports_what_a_host_would_hit():
    if not shutil.which("npm"):
        return
    ok = F.smoke(project(), INFO)
    assert ok["findings"] == [] and ok["db"] == "disconnected" and "MONGODB_URI" in ok["notes"][0], ok
    crash = F.smoke(project(**{"server/index.js": "console.error('MONGODB_URI is required'); process.exit(1)"}), INFO)
    assert "stopped with code 1" in crash["findings"][0] and "MONGODB_URI is required" in crash["findings"][0]
    html404 = F.smoke(project(**{"server/index.js": SERVER.replace(
        "if (req.url.startsWith('/api/')) return json(req.method === 'POST' ? 400 : 404, { error: 'Not found' });", "")}), INFO)
    assert any("unknown /api path answers 200" in f for f in html404["findings"]), html404


def test_env_values_never_reach_the_coder():
    for tool in ("Read", "Write", "Edit"):
        assert policy.pre_tool(".", tool, {"file_path": ".env"}, True)[0] == "deny"
        assert policy.pre_tool(".", tool, {"file_path": "server/.env.local"}, True)[0] == "deny"
        assert policy.pre_tool(".", tool, {"file_path": ".env.example"}, True)[0] != "deny"
    for cmd in ("cat .env", "cp .env.example .env", "git add .env", "source .env && npm start", "head -3 server/.env.local",
                """node -e "console.log(require('fs').readFileSync('.env','utf8'))" """):
        assert policy.reads_env(cmd), cmd
    for cmd in ("cat .env.example", "ls -la .env", "echo .env >> .gitignore", "node --env-file=.env server/index.js",
                "grep -q '.env' .gitignore", "git check-ignore .env", "head -5 src/env.js", "echo $process.env.PORT",
                "cat > README.md <<'EOF'\ncopy .env.example to .env\nEOF"):
        assert not policy.reads_env(cmd), cmd


def test_photos_go_where_vite_copies_them():
    ws = project(**{"vite.config.js": "", "index.html": "<div id=root></div>", "images/a.jpg": "x",
                    "src/App.jsx": "<img src='/images/a.jpg' />"})
    assert app_check.public_images(ws) == 1 and (ws / "public/images/a.jpg").is_file() and not (ws / "images").exists()
    from coding_engine import image_fix
    assert image_fix.broken_refs(ws) == []
    ws = project(**{"vite.config.js": "", "images/a.jpg": "x", "src/App.jsx": "import a from '../images/a.jpg'"})
    assert app_check.public_images(ws) == 1 and (ws / "images/a.jpg").is_file()      # imported: the original stays


def test_client_and_server_folders_and_server_files_are_not_pages():
    ws = Path(tempfile.mkdtemp())
    for d in ("client", "server"):
        (ws / d).mkdir()
        (ws / d / "package.json").write_text(json.dumps({"dependencies": {"express": "5"} if d == "server" else {}}))
    (ws / "client/index.html").write_text("x")
    assert completeness.project_root(ws) == ws / "client" and F.server_root(ws) == ws / "server"
    assert completeness._page_file("Orders", [Path("a/server/routes/orders.js")]) is None


def test_review_keeps_only_findings_with_a_real_quote():
    ws = project()
    reply = json.dumps({"problems": [
        {"file": "server/index.js", "quote": "if (req.url === '/api/health')", "problem": "real", "fix": "f"},
        {"file": "server/index.js", "quote": "app.use(somethingInvented())", "problem": "made up", "fix": "f"},
        {"file": "nope.js", "quote": "const a = 1", "problem": "no such file", "fix": "f"}]})
    found, err = F.review(ws, "x", INFO, lambda p: {"response": reply})
    assert err == "" and len(found) == 1 and "real" in found[0]
    assert F.review(ws, "x", INFO, lambda p: {"error": "down"}) == ([], "down")
    assert F.parse_review(ws, "not json") == []


class UI:
    current_workspace_path = "C:/ws"

    def __init__(self):
        self.cards, self.steps = [], []

    def engine_agent(self, **a):
        self.cards.append(a)

    def log_tool_call(self, *a):
        pass

    def log_ai_step(self, *a, **k):
        self.steps.append(a)


def test_subagent_cards_follow_each_agent_to_its_end():
    ui = UI()
    b = MonitorBridge("t", ui, cloud=True)

    def use(tid, name, inp, parent=None):
        b.handle({"type": "assistant", "parent_tool_use_id": parent, "message": {"content": [
            {"type": "tool_use", "id": tid, "name": name, "input": inp}]}})

    use("a1", "Agent", {"subagent_type": "backend", "description": "Write the API"})
    b.handle({"type": "system", "subtype": "task_started", "task_type": "local_agent", "task_id": "T1", "tool_use_id": "a1",
              "is_backgrounded": True})
    b.handle({"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "a1", "content": "Async agent launched"}]}})
    assert b.agents_running() == 1                                  # launched is not finished
    use("w1", "Write", {"file_path": "C:/ws/server/app.js", "content": "x"}, parent="a1")
    assert ui.cards[-1]["action"] == "Write: server/app.js" and ui.cards[-1]["files"] == 1 and ui.steps == []
    b.handle({"type": "system", "subtype": "task_started", "task_type": "local_bash", "task_id": "B", "tool_use_id": "c1"})
    assert len(b.agents) == 1                                       # a background command is not an agent
    b.handle({"type": "system", "subtype": "task_notification", "task_id": "T1", "tool_use_id": "a1", "status": "completed",
              "summary": "Wrote it.", "usage": {"total_tokens": 909, "tool_uses": 1}})
    last = ui.cards[-1]
    assert b.agents_running() == 0 and (last["status"], last["tokens"], last["summary"]) == ("done", 909, "Wrote it.")
    use("a2", "Task", {"subagent_type": "reviewer"})
    b.finish(False)
    assert ui.cards[-1]["status"] == "stopped"


def test_limits_for_cloud_models():
    from proxy.model_client import lower_max_tokens
    assert lower_max_tokens(400, "max_tokens must be <= 16384", 65536) == 16384
    assert lower_max_tokens(400, "max_tokens is too large", 65536) == 32768
    assert lower_max_tokens(400, "tools are not supported", 65536) == 0 and lower_max_tokens(429, "max_tokens", 65536) == 0
    assert cli.cloud_env(0) == {} and cli.cloud_env(128_000)["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] == "32000"
    import free_models
    real, free_models._models = free_models._models, lambda pid, fetch: [{"id": "small", "context": 131072}]
    try:
        assert cli.cloud_context("x", "small") == 131072 and cli.cloud_context("x", "deepseek-v4.1-flash") == cli.CLOUD_WINDOW
        assert cli.cloud_context("x", "unknown") == 0
    finally:
        free_models._models = real
    import llm
    o = llm.role_options({"model": "nvidia/nemotron-3.5-super-vl:free"}, "openai", "reviewer")
    assert o.max_tokens == 6000 and o.timeout == 90
    assert llm.role_options({"model": "qwen2.5"}, "ollama", "reviewer").max_tokens == 800


def test_local_database_is_offered_every_time_and_used_only_on_yes():
    import tempfile
    from types import SimpleNamespace as NS
    from coding_engine.claude_code_backend import ClaudeCodeBackend
    be, real = ClaudeCodeBackend.__new__(ClaudeCodeBackend), F.local_mongo
    goal = 'Build "SpendWise", an expense tracker with sign-in: React, Express and MongoDB'

    def run(answer, found="open", ws=None, info=INFO, timeouts=True):
        ws = ws or Path(tempfile.mkdtemp(prefix="build-20261227-"))
        asked = []
        def ask(title, text, buttons, **k):
            if k and not timeouts:
                raise TypeError("timeout")
            asked.append((title, text, buttons))
            return answer
        ui = NS(ask_user=ask, log_terminal=lambda *a, **k: None)
        F.local_mongo = lambda: found
        be._offer_local_db(NS(full=info, spec=NS(ui=ui, goal=goal, goal_type="Write code")), ws)
        return ws, asked, F.read_env(ws / ".env").get("MONGODB_URI", "")
    try:
        ws, asked, uri = run("Use it")
        assert len(asked) == 1 and asked[0][2][-1] == "Leave it empty"          # what no answer means
        assert uri.startswith("mongodb://127.0.0.1:27017/spendwise-20261227-") and ".env" in (ws / ".gitignore").read_text()
        assert run("Use it", ws=ws)[1] == []                                    # already set: nothing to ask
        assert run("Use it", timeouts=False)[2]
        ws, asked, uri = run("Leave it empty")
        assert len(asked) == 1 and uri == "" and not (ws / ".env").exists()
        assert len(run("Leave it empty", ws=ws)[1]) == 1                        # the next build asks again
        for found in ("", "locked"):
            assert run("Use it", found)[1:] == ([], "")
        assert run("Use it", info=dict(INFO, db="postgres"))[1] == []
    finally:
        F.local_mongo = real


def test_local_mongo_is_not_confused_with_another_program():
    import socket
    import struct
    import threading
    def serve(reply):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        def go():
            c, _ = s.accept()
            c.recv(4096)
            c.sendall(reply)
            c.close()
            s.close()
        threading.Thread(target=go, daemon=True).start()
        return s.getsockname()[1]
    msg = lambda ok: (lambda b: struct.pack("<iiii", len(b) + 16, 2, 1, 2013) + b)(b"\0" * 5 + b"\x01ok\0" + struct.pack("<d", ok) + b"\0")
    assert F.local_mongo(port=serve(msg(1.0))) == "open" and F.local_mongo(port=serve(msg(0.0))) == "locked"
    assert F.local_mongo(port=serve(b"HTTP/1.1 400 Bad Request\r\n\r\nnope nope")) == ""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    assert F.local_mongo(port=port, timeout=0.5) == ""


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
    print("all passed")
