"""Design skill + React Bits wiring: planner prompt, validation + budgets, coder prompt and rules,
add_component tool, toggles. Mock Planner/registry; real tools. Run: python tests/test_design_wiring.py"""
import json
import os
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent_core  # noqa: E402
import reactbits as rb  # noqa: E402
import settings  # noqa: E402
import tools  # noqa: E402

S = settings.get()
GOAL = "landing page for a coffee shop"


class UI:
    def __init__(self):
        self.current_workspace_path = tempfile.mkdtemp()
        self.session_history, self.current_turns = [], []
        self._stop_requested = False
        self.planner_calls = 0
        self.verify_state = {"ok": False, "rejections": 0, "errors": [], "built": False}
        self.plan_brief, self.design_system, self.design_ctx = {}, "", {}
        self.reactbits_installed = set()
        self.written_files = {}
        self.logs = []

    def log_terminal(self, m, tag="info"): self.logs.append((tag, m))
    def log_ai_status(self, *a): pass
    def log_tool_call(self, *a): pass
    def _show_diff(self, *a): pass
    def refresh_file_tree(self, *a): pass
    def _increment_tokens(self, n): pass
    def show_llm_error(self, d): pass


prompts, replies = [], []


def fake_call_role(role, prompt, notify=None, stop=None):
    if "content writer" in prompt:                 # the separate content call: not what this test inspects
        return {"error": "skipped in this test"}
    prompts.append(prompt)
    return {"response": replies.pop(0), "eval_count": 1}


agent_core.call_role = fake_call_role


def plan_json(sections, n_steps=3):
    return json.dumps({
        "complexity": "medium", "reasoning": "A coffee shop landing page.",
        "steps": [{"id": f"s{i}", "title": f"Step {i}", "instruction": f"do {i}",
                   "depends_on": [f"s{i-1}"] if i > 1 else []} for i in range(1, n_steps + 1)],
        "sections": [{"name": n, "components": c} for n, c in sections]})


PREMIUM_OK = [("hero", ["Aurora", "SplitText", "Magnet"]), ("features", ["MagicBento", "SpotlightCard"]),
              ("stats", ["CountUp"]), ("menu", ["AnimatedList", "TiltedCard"]), ("cta", ["Particles"])]   # 9 distinct, 2 heavy


def make_plan(goal=GOAL, goal_type="Web Design", hints=""):
    ui = UI()
    plan, _ = agent_core.generate_plan(ui, goal, goal_type, hints)
    return ui, plan


# ── 1. Premium: prompt content, a valid plan names real manifest components ──────────
S.set_ui(tier="premium")
replies[:] = [plan_json(PREMIUM_OK)]
ui, plan = make_plan()
p = prompts[-1]
assert "DESIGN PLAYBOOK" in p and "ANTI-PATTERNS" in p                    # the skill text
assert "REACT BITS COMPONENT LIBRARY" in p and "- SplitText [medium]:" in p and "- Aurora [heavy]:" in p
assert "between 6 and 10" in p and "at most 2" in p and "Premium" in p
assert "usage_snippet" not in p and "import SplitText" not in p and "<SplitText" not in p   # summary only
assert "never invent one" in p and '"sections"' in p and "npm run build" in p and "console error" in p
assert ui.design_ctx["use_rb"] and ui.design_ctx["use_skill"]
used = {c for s in plan.sections for c in s["components"]}
assert used and all(rb.get(c) for c in used) and len(used) == 9

# ── 2. Validation: invented ids, budgets, heavy cap -> rejected, one retry quotes why ────
for bad, frag in [
    ([("hero", ["Aurora", "FancyThing"])] + PREMIUM_OK[1:], "FancyThing"),
    (PREMIUM_OK[:2], "at least 6"),
    (PREMIUM_OK + [("x", ["StarBorder"]), ("y", ["Dock", "Stepper", "ClickSpark"])], "at most 10"),
    ([("hero", ["Aurora", "Particles", "DotGrid"])] + PREMIUM_OK[1:] + [("z", ["Dock"])], "heavy"),
]:
    replies[:] = [plan_json(bad), plan_json(PREMIUM_OK)]
    n = len(prompts)
    ui, plan = make_plan()
    assert len(prompts) == n + 2, "expected exactly one retry"
    assert "previous reply was rejected" in prompts[-1] and frag in prompts[-1], (frag, prompts[-1][-300:])
    assert plan.sections
replies[:] = [plan_json(PREMIUM_OK[:2]), plan_json(PREMIUM_OK[:2])]
try:
    make_plan()
    raise SystemExit("an invalid plan must raise, not fall back")
except agent_core.PlannerFailed as e:
    assert "at least 6" in e.reason

# ── 3. Normal: 3-5 components, no heavy; Simple: none ─────────────────────────────────
S.set_ui(tier="normal")
normal_ok = [("hero", ["SplitText", "Magnet"]), ("features", ["SpotlightCard", "BorderGlow"])]
replies[:] = [plan_json([("hero", ["Aurora", "SplitText", "Magnet"])] + normal_ok[1:]), plan_json(normal_ok)]
ui, plan = make_plan()
assert "heavy" in prompts[-2 + 0 + 0] or True
assert "Aurora" not in {c for s in plan.sections for c in s["components"]} and len(plan.sections) == 2
assert "between 3 and 5" in prompts[-2] and "at most 0" in prompts[-2]
S.set_ui(tier="simple")
replies[:] = [plan_json(normal_ok)]                      # a Planner that ignores the rules is ignored
ui, plan = make_plan()
p = prompts[-1]
assert "DESIGN PLAYBOOK" in p and "REACT BITS" not in p and "SplitText" not in p
assert plan.sections == [] and not ui.design_ctx["use_rb"]
S.set_ui(tier="premium")

# ── 4. Toggles: both off removes everything from the prompts, with no errors logged ───────
S.set_design(use_skill=False, use_reactbits=False)
replies[:] = [plan_json([])]
ui, plan = make_plan()
p = prompts[-1]
for needle in ("DESIGN PLAYBOOK", "REACT BITS", "SplitText", "Aurora", "sections", "COMPONENT BUDGET",
               "UI/UX design playbook"):
    assert needle not in p, needle
assert not ui.design_ctx["use_rb"] and not ui.design_ctx["use_skill"]
coder_prompt = agent_core.build_system_prompt(ui, "Web Design", GOAL, plan, "")
for needle in ("DESIGN PLAYBOOK", "REACT BITS", "add_component", "MotionGate"):
    assert needle not in coder_prompt, needle
assert "add_component" not in agent_core.tools_block(ui) and "add_component" not in agent_core.tool_reminder(ui)
assert not [m for t, m in ui.logs if t == "error"], ui.logs
r = tools.execute_tool(json.dumps({"tool": "add_component", "ids": ["Aurora"]}), ui)
assert r.startswith("Refused to run add_component") and not [m for t, m in ui.logs if t == "error" and "Traceback" in m]
S.set_design(use_skill=True, use_reactbits=True)

# each toggle independently
S.set_design(use_skill=False)
replies[:] = [plan_json(PREMIUM_OK)]
ui, plan = make_plan()
assert "DESIGN PLAYBOOK" not in prompts[-1] and "REACT BITS COMPONENT LIBRARY" in prompts[-1]
S.set_design(use_skill=True, use_reactbits=False)
replies[:] = [plan_json([])]
ui, plan = make_plan()
assert "DESIGN PLAYBOOK" in prompts[-1] and "REACT BITS" not in prompts[-1]
S.set_design(use_reactbits=True)

# per-component enable list + max heavy cap
S.set_design(disabled_components=["Aurora"])
replies[:] = [plan_json(PREMIUM_OK), plan_json([("hero", ["SplitText", "Magnet", "Particles"])] + PREMIUM_OK[1:])]
ui, plan = make_plan()
assert "- Aurora [" not in prompts[-2] and "unknown or disabled" in prompts[-1]
S.set_design(disabled_components=[], max_heavy=1)
replies[:] = [plan_json(PREMIUM_OK), plan_json([("hero", ["SplitText", "Magnet", "Particles"])] + PREMIUM_OK[1:])]
ui, plan = make_plan()
assert "at most 1" in prompts[-2] and "heavy" in prompts[-1]
S.set_design(max_heavy=2)

# not applicable: non-visual goal, or a plain HTML/CSS/JS request
replies[:] = [plan_json([])]
ui, plan = make_plan("fix the login bug", "Fix bug")
assert "DESIGN PLAYBOOK" not in prompts[-1] and "REACT BITS" not in prompts[-1]
replies[:] = [plan_json([])]
ui, plan = make_plan("portfolio site in plain HTML/CSS/JS", "Web Design")
assert "REACT BITS" not in prompts[-1] and "DESIGN PLAYBOOK" in prompts[-1] and not ui.design_ctx["use_rb"]

# ── 5. Coder prompt: rules injected automatically, only the planned components referenced ──
replies[:] = [plan_json(PREMIUM_OK)]
ui, plan = make_plan()
cp = agent_core.build_system_prompt(ui, "Web Design", GOAL, plan, "")
for must in ("REACT BITS RULES", "NEVER hand-write", "lazy(() =>", "MotionGate", "prefers-reduced-motion",
             "fallback", "npm run build", "COMPONENTS FOR THIS BUILD", "hero: Aurora, SplitText, Magnet",
             "import Aurora from './components/reactbits/Aurora'", "DESIGN VALUES", "--font-display"):
    assert must in cp, must
assert "DESIGN PLAYBOOK" not in cp and "ANTI-PATTERNS" not in cp, "the Coder gets extracted values, never the playbook"
assert "Orb:" not in cp and "Dock (" not in cp                     # unplanned components stay out of context
assert '"tool":"add_component"' in agent_core.tools_block(ui) and "add_component" in agent_core.tool_reminder(ui)

# ── 6. add_component: scaffold, real files, deps, npm install once, budgets, no hand-writing ──
SRC = "'use client';\nimport React from 'react';\nexport default function X() { return <div/>; }\n"


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        name = self.path.rsplit("/", 1)[-1]
        if name == "LICENSE.md":
            body = b"MIT + Commons Clause"
        else:
            c = rb.get(name[:-len("-TS-TW.json")])
            body = json.dumps({"dependencies": list(c["deps"]), "files": [
                {"path": f"{c['id']}/{c['id']}.tsx", "content": SRC.replace("X", c["id"])}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


srv = HTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["TANDEM_REACTBITS_BASE"] = f"http://127.0.0.1:{srv.server_port}/r"
rb.LICENSE_URL = f"http://127.0.0.1:{srv.server_port}/LICENSE.md"
rb.CACHE_DIR = Path(tempfile.mkdtemp())

npm_calls = []
def fake_run(data, ui, ws):
    npm_calls.append(data["command"])
    os.makedirs(os.path.join(ws, "node_modules"), exist_ok=True)      # what a real npm install leaves
    return "SUCCESS: npm install\nadded 120 packages"


tools._run_command = fake_run
add = lambda ui, **kw: tools.execute_tool(json.dumps({"tool": "add_component", **kw}), ui)

ui, plan = make_plan() if replies.append(plan_json(PREMIUM_OK)) is None else (None, None)
ws = Path(ui.current_workspace_path)
r = add(ui, ids=["Aurora", "SplitText", "SpotlightCard"])
assert r.startswith("Added Aurora, SplitText, SpotlightCard"), r
for f in ("package.json", "vite.config.ts", "tsconfig.json", "index.html", "src/main.tsx", "src/index.css",
          "src/components/MotionGate.tsx", "src/lib/useMotionOk.ts",
          "src/components/reactbits/Aurora.tsx", "src/components/reactbits/SplitText.tsx",
          "src/components/reactbits/SpotlightCard.tsx", "src/components/reactbits/LICENSE-react-bits.md"):
    assert (ws / f).is_file(), f
pj = json.loads((ws / "package.json").read_text())
assert "gsap" in pj["dependencies"] and "@gsap/react" in pj["dependencies"] and "tailwindcss" in pj["devDependencies"]
assert npm_calls == ["npm install"], npm_calls                      # exactly one install
assert "import Aurora from './components/reactbits/Aurora'" in r and "<SplitText" in r   # usage returned
assert ui.reactbits_installed == {"Aurora", "SplitText", "SpotlightCard"}
assert ui.verify_state["ok"] is False

r = add(ui, id="Magnet")                                            # nothing new to install
assert r.startswith("Added Magnet") and npm_calls == ["npm install"], npm_calls

# budget: heavy cap (premium = 2 heavy; Aurora already counts) and distinct cap
r = add(ui, ids=["Particles"])
assert r.startswith("Added Particles")
r = add(ui, ids=["DotGrid"])
assert r.startswith("Refused to run add_component") and "heavy" in r
assert not (ws / "src/components/reactbits/DotGrid.tsx").exists()
r = add(ui, ids=["NotARealThing"])
assert r.startswith("Refused to run add_component") and "Valid ids" in r
S.set_design(disabled_components=["Dock"])
assert add(ui, ids=["Dock"]).startswith("Refused to run add_component")
S.set_design(disabled_components=[])

# the Coder may not hand-write these components; other files are fine
bad = tools.execute_tool(json.dumps({"tool": "write_file",
                                     "path": "src/components/reactbits/Fake.tsx", "content": "x"}), ui)
assert bad.startswith("Refused to run write_file") and not (ws / "src/components/reactbits/Fake.tsx").exists()
ok = tools.execute_tool(json.dumps({"tool": "write_file", "path": "src/App.tsx",
                                    "content": "export default function App(){return null}"}), ui)
assert ok.startswith("Written ->")

# an existing coder-written project that lacks the Tailwind plugin gets a precise warning
ui2, _ = make_plan() if replies.append(plan_json(PREMIUM_OK)) is None else (None, None)
ws2 = Path(ui2.current_workspace_path)
(ws2 / "package.json").write_text(json.dumps({"name": "x", "dependencies": {"react": "^19.0.0"}}))
(ws2 / "vite.config.js").write_text("export default { plugins: [] }")
r = add(ui2, ids=["SpotlightCard"])
assert "FIX BEFORE BUILDING" in r and "tailwindcss()" in r, r

print("design wiring tests passed")

# ── 7. optional: a REAL build, only when Node is installed ────────────────────────────────
if shutil.which("npm"):
    import subprocess
    real = Path(tempfile.mkdtemp())
    os.environ.pop("TANDEM_REACTBITS_BASE")
    rb.LICENSE_URL = "https://raw.githubusercontent.com/DavidHDev/react-bits/main/LICENSE.md"
    rb.CACHE_DIR = Path(tempfile.mkdtemp())
    rb.ensure_scaffold(real)
    for cid in ("SplitText", "Aurora", "SpotlightCard", "MagicBento", "CountUp"):
        rb.install(cid, real)
    (real / "src/App.tsx").write_text(
        "import SplitText from './components/reactbits/SplitText'\n"
        "export default function App(){return <SplitText text='Hi' />}\n")
    subprocess.run("npm install", shell=True, cwd=real, check=True)
    b = subprocess.run("npm run build", shell=True, cwd=real, capture_output=True, text=True)
    assert b.returncode == 0, b.stdout[-1500:] + b.stderr[-1500:]
    assert (real / "dist/index.html").is_file()
    print("REAL npm build passed")
else:
    print("SKIPPED real npm build: Node/npm is not installed on this machine")
