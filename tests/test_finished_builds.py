"""An inventory app (React in frontend/, Express in backend/) ended with a broken build: the checklist asked for files
that cannot exist, told the coder to delete its own product form, no page was ever opened, and the rounds ran out.

Run: python -m pytest tests/test_finished_builds.py
"""
import json
import sys
from pathlib import Path
from types import SimpleNamespace as NS

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import design_brief  # noqa: E402
import webkit  # noqa: E402
from coding_engine import app_check, claude_code_backend as cb, completeness as C, fullstack as F, image_fix, product_look  # noqa: E402
from coding_engine import validation  # noqa: E402

GOAL = """Build an inventory management web application called **Stockify** with React, Express and MongoDB, with login.
Frontend:
- frontend/index.html
- frontend/src/main.jsx
- frontend/src/pages/
Backend:
- backend/server.js
- backend/controllers/
Design direction:
- Clean typography using Inter or Plus Jakarta Sans.
- Dark charcoal sidebar.
- Professional green, blue, and orange status indicators.
Create a persistent sidebar with:
1. Dashboard
2. Products
"""
BODY = "export default function {n}() {{\n  return <section className=\"page\"><h1>{n}</h1><p>" + "Stock levels. " * 20 + \
       "</p></section>;\n}}\n"


def _app(root: Path, form=True):
    for d in ("frontend/src/pages", "backend/controllers", "images"):
        (root / d).mkdir(parents=True)
    (root / "package.json").write_text(json.dumps({"scripts": {
        "dev": "concurrently \"vite --config frontend/vite.config.js\" \"node backend/server.js\"", "start": "node backend/server.js",
        "build": "vite build --config frontend/vite.config.js"}, "dependencies": {"express": "1", "mongoose": "1"}}))
    f = root / "frontend"
    (f / "index.html").write_text('<div id="root"></div><script type="module" src="/src/main.jsx"></script>' + " " * 50)
    (f / "vite.config.js").write_text("export default { root: 'frontend', build: { outDir: '../frontend/dist' } };\n")
    (f / "src" / "main.jsx").write_text("import App from './App.jsx';\nimport './style.css';\nrender(<App />);\n")
    (f / "src" / "style.css").write_text(".a { color: var(--text); padding: 4px; margin: 4px; }\n" * 5)
    (f / "src" / "App.jsx").write_text(
        "import Dashboard from './pages/Dashboard.jsx';\nimport Products from './pages/Products.jsx';\n"
        "import ProductForm from './pages/ProductForm.jsx';\nexport default function App() {\n  return <Routes>"
        "<Route path=\"/\" element={<Dashboard />} /><Route path=\"/products\" element={<Products />} />"
        "<Route path=\"/products/new\" element={<ProductForm />} /></Routes>;\n}\n")
    for n in ("Dashboard", "Products") + (("ProductForm",) if form else ()):
        (f / "src" / "pages" / f"{n}.jsx").write_text(BODY.format(n=n))
    (root / "backend" / "server.js").write_text("import express from 'express';\nexpress().listen(process.env.PORT);\n" + "// x\n" * 30)
    (root / "backend" / "controllers" / "products.js").write_text("export const list = (req, res) => res.json([]);\n" * 5)


def _ui():
    return NS(file_map=[{"path": "frontend/src/style.css", "role": "css"}, {"path": "frontend/src/style.css (updates)", "role": "polish"},
                        {"path": "package.json (scripts add)", "role": "scripts"}, {"path": "frontend/src/pages/ProductForm.jsx", "role": "form"}],
              site_content=None, plan=None, acceptance_text="")


def test_notes_in_paths_are_removed():
    for p, want in (("src/a.css (updates)", "src/a.css"), ("package.json (scripts add)", "package.json"), ("src/App.jsx - update", "src/App.jsx"),
                    ("src/app/(auth)/login/page.tsx", "src/app/(auth)/login/page.tsx"), ("README.md", "README.md")):
        assert C.clean_path(p) == want
    plan, ui = NS(steps=[NS(files=["src/a.css", "src/a.css (updates)"])]), _ui()
    C.tidy_paths(plan, ui.file_map)
    assert plan.steps[0].files == ["src/a.css"] and len(ui.file_map) == 3


def test_a_finished_app_in_frontend_passes_the_checklist(tmp_path):
    _app(tmp_path)
    items = C.manifest(_ui(), GOAL)
    assert {i["path"] for i in items if i["kind"] == "dir"} == {"frontend/src/pages", "backend/controllers"}
    assert C.check(tmp_path, items) == []                     # nothing to delete, nothing that cannot exist
    (tmp_path / "frontend/src/pages/Pricing.jsx").write_text(BODY.format(n="Pricing"))
    app = tmp_path / "frontend/src/App.jsx"
    app.write_text("import Pricing from './pages/Pricing.jsx';\n" + app.read_text())
    assert [m for m in C.check(tmp_path, items) if m.startswith("unrequested page: Pricing")]


def test_a_deleted_file_that_is_still_imported_is_named(tmp_path):
    _app(tmp_path, form=False)
    found = C.broken_imports(tmp_path)
    assert len(found) == 1 and "frontend/src/App.jsx imports './pages/ProductForm.jsx'" in found[0] and C.is_blocker(found[0])
    (tmp_path / "frontend/src/ok.js").write_text("// import x from './gone.js'\nimport './style.css?inline';\nimport y from '@/App';\n"
                                                 "import z from 'react';\nconst P = () => import('./pages/Products');\n")
    assert len(C.broken_imports(tmp_path)) == 1


def test_rounds_go_on_until_the_app_builds():
    bad = ["build: `npm run build` fails: x"]
    assert C.should_continue(bad, 3, 1, 3) and C.should_continue(bad, 5, 1, 3) and not C.should_continue(bad, 6, 1, 3)
    assert not C.should_continue(bad, 0, None, 0)                          # switched off in Settings
    assert C.should_continue(["new"], 1, 1, 3, before=["old"]) and not C.should_continue(["old"], 1, 1, 3, before=["old"])
    text = C.app_round_prompt(["broken import: a", "missing file: b"], [], [], 9, ["build: c", "server: d"])
    assert text.index("does not build or start") < text.index("broken import: a") < text.index("server: d") < text.index("missing file: b")
    assert text.count("build: c") == 1


def test_folders_scripts_and_hosting_follow_the_layout(tmp_path):
    _app(tmp_path)
    assert C.front_root(tmp_path) == tmp_path / "frontend" and F.dist_rel(tmp_path) == "frontend/dist"
    _, cwd, args = app_check._vite_setup(tmp_path)
    assert cwd == tmp_path and args == ["--config", "frontend/vite.config.js"]
    info = F.detect(GOAL)
    assert (info["front_dir"], info["server_dir"], info["entry"]) == ("frontend", "backend", "server.js")
    rules = F.coder_rules(info, True) + F.planner_rules(info) + json.dumps(F.agents(info))
    assert "frontend/src/api/client.js" in rules and "node backend/server.js" in rules and " server/" not in rules and " src/" not in rules
    plain = F.detect("A React, Express and MongoDB app with login")
    assert "front_dir" not in plain and "server/index.js" in F.coder_rules(plain) and F.agents(plain) == F._agents()
    (tmp_path / "Dockerfile").write_text("COPY --from=build /app/dist ./dist\n")
    F.finalize(tmp_path, info)
    assert "COPY --from=build /app/frontend/dist ./frontend/dist" in (tmp_path / "Dockerfile").read_text()
    webkit.install_app(tmp_path, dict(design_brief.DEFAULT_BRIEF))
    assert (tmp_path / "frontend/src/styles/tandem-ui.css").is_file() and webkit.wire_app(tmp_path)
    assert "`frontend/src/main.jsx`" in webkit.app_contract(None, "frontend")


def test_photos_keep_an_address_the_browser_can_open(tmp_path, monkeypatch):
    import images
    _app(tmp_path)
    page = tmp_path / "frontend/src/pages/Products.jsx"
    page.write_text('const a = <img src="/images/gone.jpg" alt="Keyboard" />;\n')
    monkeypatch.setattr(images, "process", lambda ws, needs, *a, **k: {"images": {
        n["id"]: NS(src="images/new.jpg", fallback=False) for n in needs}, "credits": []})
    image_fix.repair(tmp_path, GOAL, {}, providers=[])
    assert 'src="/images/new.jpg"' in page.read_text()
    cfg = tmp_path / "frontend/vite.config.js"
    cfg.write_text("export default { publicDir: '../images' };\n")
    (tmp_path / "images/hero.jpg").write_bytes(b"x")
    page.write_text('const a = <img src="/hero.jpg" alt="Office" />;\n')
    assert app_check.image_prefix(tmp_path) == "/" and image_fix.broken_refs(tmp_path) == []


def test_the_request_decides_fonts_sidebar_and_photos():
    raw = {"fonts": {"display": "Bodoni Moda", "body": "Jost"}, "palette": {"bg": "#FAFAF9", "surface": "#FFFFFF", "accent": "#A16207"}}
    b = design_brief.validate(raw, [])[0]
    assert product_look.is_software(GOAL) and not product_look.is_software("An online store for shoes with an admin dashboard")
    assert not product_look.is_software("A hotel booking website")
    design_brief.honour(b, GOAL, True)
    assert b["fonts"] == {"display": "Inter", "body": "Plus Jakarta Sans"} and b["palette"]["accent"] == "#4F46E5"
    assert ".sidebar { --surface: #1D2126" in design_brief.sidebar_css(b)
    cafe = design_brief.validate(raw, [])[0]                     # a cafe keeps the Planner's look
    assert design_brief.honour(cafe, "A website for a coffee house") == [] and design_brief.sidebar_css(cafe) == ""


def test_questions_are_answered_as_long_as_the_work_moves(tmp_path, monkeypatch):
    be = cb.ClaudeCodeBackend.__new__(cb.ClaudeCodeBackend)
    be._ui, be._completeness = lambda *a, **k: None, lambda *a: (["missing file: a.js"], [1])
    rec = NS(go_ons=0, resumed=False, session_id="s", metrics={}, manifest=[1])
    spec, ask = NS(goal_type="Write code", ui=NS()), {"result": "Half is done. Which one do you want?\nA. This\nB. That"}
    for i in range(6):
        (tmp_path / f"{i}.js").write_text("x")
        assert be._go_on(rec, tmp_path, spec, ask, 1)
    assert be._go_on(rec, tmp_path, spec, ask, 1) and not be._go_on(rec, tmp_path, spec, ask, 1)      # nothing written since


def test_only_its_own_check_database_is_dropped(monkeypatch):
    monkeypatch.setattr(F.socket, "create_connection", lambda *a, **k: (_ for _ in ()).throw(AssertionError("must not connect")))
    for uri in ("", "mongodb://127.0.0.1:27017/shop", "mongodb+srv://u:p@x.mongodb.net/tandem-check-0123456789",
                "mongodb://127.0.0.1:27017/tandem-check-", "mongodb://127.0.0.1:27017/tandem-check-0123456789/x"):
        assert F.drop_check_db(uri) is False


def test_a_broken_build_goes_back_before_the_review(tmp_path, monkeypatch):
    """The rounds were used up and the Reviewer got a project that did not build."""
    from coding_engine.base import TaskRecord, TaskSpec

    class UI:
        _stop_requested = False

        def __getattr__(self, name):
            if name.startswith("_"):
                raise AttributeError(name)
            return lambda *a, **k: None

    _app(tmp_path, form=False)
    monkeypatch.setattr(validation, "ensure_installed", lambda *a, **k: None)
    sent, reviews, opened = [], [], []
    be = cb.ClaudeCodeBackend.__new__(cb.ClaudeCodeBackend)
    be._run = lambda rec, sid, n, text: sent.append(text)
    be._repair_images = lambda *a: []
    be._full_checks = lambda *a: ["build: `npm run build` fails: Could not resolve ./pages/ProductForm.jsx"]
    be._code_review = lambda *a: reviews.append(1) or []
    be._app_checks = lambda rec, ws, spec, cfg, broken: opened.append(broken) or ([], [], {"skipped": "x"})

    def finish(rounds):
        sp = TaskSpec(task_id="t", goal=GOAL, goal_type="Write code", workspace=str(tmp_path), ui=UI())
        rec = TaskRecord(sp, "claude_code")
        rec.cancel_requested, rec.session_id, rec.manifest = False, "s" * 36, []
        rec.full, rec.full_own, rec.completion_rounds, rec.completion_prev = F.detect(GOAL), True, rounds, 1
        be._finish(rec, str(tmp_path), sp, NS(tool_counts={}, lost_writes=0, turns=1, malformed=0, upstream_tokens={}), {}, {},
                   {"subtype": "success", "result": "Done."}, 0, False, {"run_tests": False, "fix_rounds": 0}, fix_round=rounds)
        return rec
    finish(3)                                                  # the normal rounds are used up
    assert len(sent) == 1 and "does not build or start" in sent[0] and opened == [True] and not reviews
    rec = finish(6)                                            # truly the end: it is said, first on the card
    assert len(sent) == 1 and not reviews and rec.result["verdict"] == "completed_with_issues"
    assert rec.result["issues"][0].startswith(("build:", "broken import:"))
