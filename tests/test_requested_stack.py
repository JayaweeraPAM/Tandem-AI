"""The technology the user names is part of the request: a Next.js request must not end as a Vite site.
From the CineVault build of 2026-12-31 (asked for Next.js + MongoDB, delivered a browser-only Vite app)."""
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from coding_engine import claude_code_backend as cb                              # noqa: E402
from coding_engine import completeness, spec as build_spec, stack, validation   # noqa: E402
from coding_engine.base import TaskRecord, TaskSpec                              # noqa: E402

GOAL = ("Build CineVault, a movie site.\nTechnology:\n- Next.js (App Router)\n- MongoDB with Mongoose\n- Tailwind CSS\n"
        "Pages:\n- Home\n- Movies\n- Collections\n- Watchlist\n")
NEXT = stack.wanted(GOAL)
BUILDS = Path.home() / "Documents" / "AI Agent Builds"


@pytest.mark.parametrize("text, want", [
    (GOAL, "next"), ("Build a Next.js dashboard", "next"), ("Use Next.js 15, Tailwind", "next"),
    ("Create a store using react, next.js and mongodb", "next"), ("Full stack React/Next.js app", "next"),
    ("Migrate from Vue to Next.js", "next"), ("Next.js-based shop", "next"), ("Create a todo app in Vue", "vue"),
    ("Nuxt/Vue store with MongoDB", "nuxt"), ("Make a portfolio with SvelteKit and Tailwind", "sveltekit"),
    ("Build with Angular and Tailwind", "angular"), ("Make an Astro site", "astro"),
    # not a choice of technology
    ("Build a landing page for my Next.js course", None), ("A blog about Vue vs React", None),
    ("a shop, no Next.js, plain React", None), ("Build a site for Angular developers", None),
    ("a site in Angular style lamps", None), ("an astrology site with astro readings", None),
    ("Build a svelte modern design", None), ("A React app that looks like next.js docs", None),
    ("React + Vite app", None), ("a portfolio website for a designer", None), ("", None),
])
def test_wanted(text, want):
    assert (stack.wanted(text) or {}).get("id") == want


def test_mongo_express_and_followups():
    assert NEXT == {"id": "next", "name": "Next.js", "mongo": True, "express": False}
    assert not stack.wanted("Next.js app without a database")["mongo"]
    vue = stack.wanted("Frontend: Vue 3\nBackend: Express + MongoDB")
    assert vue["id"] == "vue" and not vue["mongo"]
    assert stack.wanted_in_followup("convert it to Next.js")["id"] == "next"
    assert stack.wanted_in_followup("why didn't you use Next.js?") is None
    assert stack.wanted(GOAL, "", "Research") is None


def test_rules_fit_the_technology():
    rules = stack.adapt_rules(cb.SYSTEM_RULES + cb.VISUAL_RULES, NEXT) + stack.coder_rules(NEXT)
    assert "vite.config" not in rules and "do\n    not install anything" not in rules
    assert "import it first in src/app/layout.tsx" in rules and "never in localStorage" in rules
    assert stack.adapt_rules(cb.SYSTEM_RULES, None) == cb.SYSTEM_RULES and stack.coder_rules(None) == ""
    assert "src/app/<route>/page.tsx" in stack.planner_rules(NEXT)
    import agent_core
    ui = SimpleNamespace(current_workspace_path=".")
    assert "Plan a Next.js project" in agent_core.build_plan_prompt(ui, GOAL, "Full-stack app", "")
    assert "TECHNOLOGY: the user" not in agent_core.build_plan_prompt(ui, "Build a React app", "Write code", "")
    assert agent_core.detect_stack("Make an Astro site") == "framework"


def test_contract_and_checklist():
    import webkit
    c = webkit.app_contract(NEXT)
    assert "src/app/layout.tsx" in c and not any(x in c for x in ("main.jsx", "NavLink", "Outlet", "src/pages"))
    assert "src/main.jsx" in webkit.app_contract()
    md = completeness.markdown(completeness.manifest(None, GOAL, stack=NEXT))
    assert "built with **Next.js**" in md and "src/app/movies/page.tsx" in md and ".jsx" not in md
    assert "pages/Movies.jsx" in completeness.markdown(completeness.manifest(None, GOAL))


def test_plan_paths_are_corrected():
    plan = SimpleNamespace(steps=[SimpleNamespace(files=["nextjs-config.ts", "tailwind-config.ts", "index.html",
                                                         "app/movies/page.tsx", "src/lib/db.ts"])])
    fm = [{"path": "app/api/auth/[...]/route.ts", "links_to": ["models/User.ts"]}, {"path": "models/User.ts", "links_to": []},
          {"path": "middleware.ts", "links_to": []}, {"path": "tmdb-service.ts", "links_to": []},
          {"path": "src/main.jsx", "links_to": []}, {"path": "public/logo.svg", "links_to": []}]
    ren = stack.tidy_plan(NEXT, GOAL, plan, fm)
    assert plan.steps[0].files == ["next.config.ts", "tailwind.config.ts", "src/app/movies/page.tsx", "src/lib/db.ts"]
    assert [r["path"] for r in fm] == ["src/app/api/auth/[...nextauth]/route.ts", "src/models/User.ts",
                                       "src/middleware.ts", "src/lib/tmdb-service.ts", "public/logo.svg"]
    assert fm[0]["links_to"] == ["src/models/User.ts"]
    assert stack.rename_in("see `app/movies/page.tsx`, src/app/movies/page.tsx", ren) == \
        "see `src/app/movies/page.tsx`, src/app/movies/page.tsx"
    # the user's own layout wins
    fm = [{"path": "app/page.tsx", "links_to": []}]
    stack.tidy_plan(NEXT, "Next.js with app/page.tsx and app/api/movies", SimpleNamespace(steps=[]), fm)
    assert fm[0]["path"] == "app/page.tsx"


def _pkg(**deps):
    return json.dumps({"dependencies": deps})


def test_gate_refuses_the_first_wrong_step():
    def g(tool, **tin):
        return stack.gate(NEXT, {"denials": 0}, tool, tin)
    assert "sets up Vite" in g("Bash", command="npm install -D vite@latest @vitejs/plugin-react > npm-install.log 2>&1")
    assert "Vite" in g("Bash", command="npm create vite . -- --template react")
    assert g("Write", file_path="C:\\w\\vite.config.ts", content="export default {plugins: [react()]}")
    assert g("Write", file_path="/w/src/main.tsx", content="")
    assert "without `next`" in g("Write", file_path="/w/package.json", content=_pkg(vite="5", react="18"))
    # allowed: the right packages, tests with vitest, everything else
    assert g("Bash", command="npm install > npm-install.log 2>&1") is None
    assert g("Bash", command="npm i next react react-dom mongoose") is None
    assert g("Bash", command="npm i -D vitest vite @vitejs/plugin-react") is None
    assert g("Write", file_path="/w/vite.config.ts", content="defineConfig({ test: {environment: 'jsdom'} })") is None
    assert g("Write", file_path="/w/package.json", content=_pkg(next="15", react="19")) is None
    assert g("Write", file_path="/w/src/app/page.tsx", content="") is None
    assert stack.gate(None, {"denials": 0}, "Bash", {"command": "npm i vite"}) is None
    state = {"denials": 0}                                 # never blocks for ever
    said = [stack.gate(NEXT, state, "Bash", {"command": "npm i vite"}) for _ in range(6)]
    assert [bool(x) for x in said] == [True] * 4 + [False] * 2
    vue = stack.wanted("Create a todo app in Vue")
    assert stack.gate(vue, {"denials": 0}, "Bash", {"command": "npm i vue vite @vitejs/plugin-vue"}) is None
    assert "Next.js" in stack.gate(vue, {"denials": 0}, "Bash", {"command": "npm i next"})


def _write(ws, **files):
    for name, text in files.items():
        p = Path(ws) / name.replace("__", "/")
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def _vite_app(ws):
    files = {"package.json": _pkg(vite="5", react="18"), "index.html": "<div id=root></div>",
             "src/main.jsx": "import App from './App'", "src/App.jsx": "localStorage.setItem('users', '[]')"}
    _write(ws, **{k.replace("/", "__"): v for k, v in files.items()})


def _next_app(ws):
    files = {"package.json": _pkg(next="15", react="19", mongoose="8"), "src/app/page.tsx": "export default function P(){}",
             "src/lib/db.ts": "import mongoose from 'mongoose'"}
    _write(ws, **{k.replace("/", "__"): v for k, v in files.items()})


def test_findings(tmp_path):
    assert stack.findings(tmp_path, NEXT) == [] and stack.findings(tmp_path, None) == []
    _write(tmp_path / "css", **{"src__styles__tandem-ui.css": "x"})
    assert stack.findings(tmp_path / "css", NEXT) == []                 # only what Tandem itself put there
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    _vite_app(a)
    found = stack.findings(a, NEXT)
    assert len(found) == 2 and "Vite project" in found[0] and "localStorage" in found[1]
    _next_app(b)
    assert stack.findings(b, NEXT) == []
    _next_app(c / "app")                                   # one subfolder holds the app
    assert stack.findings(c, NEXT) == []
    _write(b, index__html="", **{"index.html": "x", "src__main.jsx": "y"})
    assert "second, Vite-style app" in stack.findings(b, NEXT)[0]
    prompt = stack.fix_prompt(NEXT, found)
    assert found[0] in prompt and "src/app/<route>/page.tsx" in prompt and "npm run build" in prompt


@pytest.mark.parametrize("name, wrong", [("build-20261231-094941", True), ("build-20261230-174928", False)])
def test_real_builds(name, wrong):
    if not (BUILDS / name).is_dir():
        pytest.skip("only on the machine with the builds")
    assert bool(stack.findings(BUILDS / name, NEXT)) is wrong


class UI:
    _stop_requested = False

    def __init__(self, ws):
        self.current_workspace_path, self.calls = str(ws), []

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return lambda *a, **k: self.calls.append((name, a, k))


def _finish(monkeypatch, ws, rounds, result=None, manifest=None):
    """_finish on a finished run; returns (rec, ui, the prompts it sent back, whether npm ran)."""
    sent, npm = [], []
    monkeypatch.setattr(validation, "ensure_installed", lambda *a, **k: npm.append(1))
    monkeypatch.setattr(validation, "run_tests", lambda *a, **k: [])
    be = cb.ClaudeCodeBackend.__new__(cb.ClaudeCodeBackend)
    be._run = lambda rec, sid, n, text: sent.append(text)
    be._repair_images = lambda *a: []
    be._full_checks = lambda *a: []
    be._app_checks = lambda *a: ([], [], {})
    ui = UI(ws)
    sp = TaskSpec(task_id="t1", goal=GOAL, goal_type="Write code", workspace=str(ws), ui=ui)
    rec = TaskRecord(sp, "claude_code")
    rec.cancel_requested = False
    rec.session_id, rec.stack, rec.stack_rounds, rec.manifest = "s" * 36, NEXT, rounds, manifest or []
    bridge = SimpleNamespace(tool_counts={}, lost_writes=0, turns=1, malformed=0, upstream_tokens={})
    be._finish(rec, str(ws), sp, bridge, {}, {}, result or {"subtype": "success", "result": "Done."}, 0, False,
               {"run_tests": False, "fix_rounds": 0}, fix_round=rounds)
    return rec, ui, sent, npm


def test_wrong_technology_goes_back_before_other_checks(tmp_path, monkeypatch):
    _vite_app(tmp_path)
    missing = [{"kind": "file", "name": "page.tsx", "path": "src/app/movies/page.tsx", "why": ""}]
    rec, ui, sent, npm = _finish(monkeypatch, tmp_path, 0, manifest=missing)
    assert rec.stack_rounds == 1 and len(sent) == 1 and "real Next.js project" in sent[0] and not npm
    assert any("Wrong technology" in str(a) for n, a, k in ui.calls if n == "engine_note")
    # both rounds used up: no "add the missing files" round, and the result card says it first
    rec, ui, sent, npm = _finish(monkeypatch, tmp_path, stack.MAX_ROUNDS, manifest=missing)
    assert sent == [] and rec.result["verdict"] == "completed_with_issues"
    assert rec.result["issues"][0].startswith("wrong technology: the request asks for Next.js")


def test_right_technology_is_left_alone(tmp_path, monkeypatch):
    _next_app(tmp_path)
    rec, ui, sent, npm = _finish(monkeypatch, tmp_path, 0)
    assert sent == [] and npm and not any("wrong technology" in i for i in rec.result["issues"])
    # a run that failed (e.g. no credit) is not sent back
    _vite_app(tmp_path / "x")
    rec, ui, sent, npm = _finish(monkeypatch, tmp_path / "x", 0,
                                 result={"subtype": "error", "is_error": True, "result": "invalid api key"})
    assert sent == []


def test_hook_denies_through_the_backend(tmp_path):
    be = cb.ClaudeCodeBackend.__new__(cb.ClaudeCodeBackend)
    out, ui = [], UI(tmp_path)
    rec = TaskRecord(TaskSpec(task_id="t2", goal=GOAL, goal_type="Write code", workspace=str(tmp_path), ui=ui), "claude_code")
    rec.stack, rec.stack_gate, rec.policy = NEXT, {"denials": 0}, {"auto": True}
    proc, bridge = SimpleNamespace(send=out.append), SimpleNamespace(permission=lambda *a: None)

    def ask(tool, tin):
        be._control(rec, proc, bridge, str(tmp_path), {"request_id": "1", "request": {
            "subtype": "hook_callback", "input": {"tool_name": tool, "tool_input": tin}}}, {}, {})
        return out[-1]["response"]["response"].get("hookSpecificOutput", {})
    d = ask("Write", {"file_path": str(tmp_path / "vite.config.ts"), "content": "export default {}"})
    assert d["permissionDecision"] == "deny" and "asked for Next.js" in d["permissionDecisionReason"]
    assert ask("Write", {"file_path": str(tmp_path / "next.config.ts"), "content": "x"}).get("permissionDecision") != "deny"
    assert getattr(rec, "denied", 0) == 0                  # not a refusal by the user: the retry rules stay as they are


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))
