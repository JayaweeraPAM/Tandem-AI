"""Small local coder (qwen2.5-coder 7B class) protections, using the failures seen in a real run."""
import json
import os
import sys
import tempfile
from types import SimpleNamespace as NS

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import coder_assist as ca  # noqa: E402
import file_mode  # noqa: E402
import tools  # noqa: E402

LOG = []
ws = tempfile.mkdtemp()
ui = NS(current_workspace_path=ws, log_terminal=lambda m, tag="info": LOG.append(m), _stop_requested=False,
        design_ctx={}, verify_state={}, written_files={}, session_history=[], reactbits_installed=set(),
        design_system="", refresh_file_tree=lambda: None, log_tool_call=lambda *a, **k: None,
        log_ai=lambda *a, **k: None, _show_diff=lambda *a, **k: None)

# 1. the malformed reply from the log: `"content="# Meridian...` -> no garbage file path
bad = ('{"tool":"write_file","path":"README.md","content="# Meridian\\n\\n## Install\\n`npm install`\\n"}')
d = tools.parse_tool_call(bad)
assert d.get("path") == "README.md", d
r = tools.execute_tool(bad, ui)                      # cut-off / malformed JSON is never written to disk
assert r.startswith("JSON parse error") and "cut off" in r, r
assert not os.path.exists(os.path.join(ws, "README.md"))
# a path that is still garbage is refused before anything touches the disk
r = tools.execute_tool('{"tool":"write_file","path":"README.md\\",\\"x=y","content":"a"}', ui)
assert r.startswith("JSON parse error") or r.startswith("Written"), r
r = tools.execute_tool(json.dumps({"tool": "write_file", "path": 'a"b<c>.txt', "content": "x"}), ui)
assert r.startswith("JSON parse error") and "valid file path" in r, r
assert not [f for f in os.listdir(ws) if "<" in f]
# raw newlines inside the JSON string (what the model emitted for package.json) parse cleanly
raw = '{"tool":"write_file","path":"package.json","content":"{\n  \\"name\\": \\"site\\"\n}"}'
assert json.loads(tools.parse_tool_call(raw)["content"]) == {"name": "site"}

# 2. looping / cut-off replies are named, not executed
loop = '{"tool":"write_file","path":"index.html","content":"' + '\\n'.join(
    ['<link href=\\"https://fonts.googleapis.com/css2?family=Roboto&display=swap\\" rel=\\"stylesheet\\">'] * 30)
assert "repeated the same line" in ca.bad_reply_reason(loop.replace("\\n", "\n"))
assert "cut off" in ca.bad_reply_reason('{"tool":"write_file","path":"a.ts","content":"export const x = ')
assert ca.bad_reply_reason('{"tool":"step_done","message":"ok"}') == ""

# a reply that reasons INSIDE the file: what ships is half of each approach (build-20261119-224530's
# BlurText.jsx kept a setIsAnimating(prev => prev) no-op under "Let's switch to a pre-rendered approach")
THINKS = """const T = () => {
  // We need to target the specific span we just added
  // Since React re-renders, we can't easily target DOM nodes here without refs
  // Alternative approach: Render all spans upfront with delays
  // Let's switch to a pre-rendered approach for better control
  return <span>hi</span>;
};
"""
why = ca.commentary_reason(THINKS)
assert "thinks aloud" in why and "Decide the approach BEFORE" in why, why
assert why == ca.bad_reply_reason(THINKS), "the tool path rejects it too"
# comments that describe what the code DOES are not commentary, and one stray aside is not enough
assert ca.commentary_reason("""/* Blur each word in turn, 100ms apart. */
// Clear the timers on unmount so a fast re-render cannot leak them.
const x = 1; // we need two of these
""") == ""
assert ca.commentary_reason("// Alternative approach: render upfront\nconst a = 1;\n") == ""
corr = file_mode.correction_line("a.jsx", "commentary", why)
assert "thinks aloud" in corr and "ONLY the complete contents" in corr, corr


# 3. Node missing: one clear message, never a retry loop of npm errors
orig = ca.node_available
ca.node_available = lambda: False
r = tools.execute_tool('{"tool":"run_command","command":"npm install"}', ui)
assert r.startswith(ca.NODE_MISSING_PREFIX) and "winget install OpenJS.NodeJS.LTS" in r, r
ca.node_available = orig

# 4. scaffold is written by code, with the libraries the spec names
GOAL = ("Build a production-quality marketing website for Meridian. React 18 + TypeScript + Vite, Tailwind, "
        "react-router-dom, Framer Motion, lucide-react, Vitest unit tests. " + "Long requirement text. " * 400)
steps = [NS(id=f"s{i}", title=f"Step {i} " + "x" * 90, instruction="Do the thing. " * 60, files=[], status="pending",
            acceptance_check="works") for i in range(1, 23)]
steps[0].files = ["package.json", "vite.config.ts", "tsconfig.json", "index.html"]
steps[0].status = "active"
plan = NS(steps=steps)
ws2 = tempfile.mkdtemp()
created = ca.scaffold_react(ws2, GOAL, plan)
pj = json.load(open(os.path.join(ws2, "package.json")))
for dep in ("react-router-dom", "framer-motion", "lucide-react"):
    assert dep in pj["dependencies"], dep
assert "vitest" in pj["devDependencies"] and pj["scripts"]["test"] == "vitest run" and pj["scripts"]["build"] == "vite build"
assert ca.step_files_exist(ws2, steps[0].files), created
assert os.path.isfile(os.path.join(ws2, "src", "main.tsx"))
assert ca.scaffold_react(ws2, GOAL, plan) == []                  # idempotent, never overwrites

# 5. the compact prompt is short and names the exact next action
ui2 = NS(current_workspace_path=ws2, design_ctx={"use_skill": True}, design_system="Style: Fintech Calm\n" * 30,
         reactbits_installed={"Aurora"})
tools_text = 'Tools - ONE raw JSON object:\n{"tool":"write_file","path":"..","content":".."}\n{"tool":"step_done","message":".."}'
p = ca.build_compact_prompt(ui2, "Web Design", GOAL, plan, steps[0], "", "", tools_text)
assert len(p) < 9000, len(p)                                       # the real run sent 37,000+ characters
assert "every file for this step exists. Reply with step_done" in p
steps[1].files = ["tailwind.config.ts"]
p2 = ca.build_compact_prompt(ui2, "Web Design", GOAL, plan, steps[1], "", "", tools_text)
assert 'NEXT: write_file path="tailwind.config.ts"' in p2 and "[ ] tailwind.config.ts" in p2
assert "QUALITY BAR" in p2 and "Aurora" in p2 and "Style: Fintech Calm" in p2
print("small coder tests passed")
