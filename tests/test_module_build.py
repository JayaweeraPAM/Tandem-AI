"""A module keeps ONE default export, and the ENGINE (not the Coder) gates the build.

Fixture: build-20261118-132231, where a step's reply was appended under the scaffold's placeholder
App.tsx. The file ended with `export default function App()` twice, so vite refused to start:
"Multiple exports with the same name "default"" - the dev server served nothing at all.

Run: python tests/test_module_build.py
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["APPDATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import autofix  # noqa: E402
import buildcheck  # noqa: E402
import file_mode  # noqa: E402
import reactbits  # noqa: E402

PLACEHOLDER = reactbits.SCAFFOLD["src/App.tsx"]      # the real scaffold, so a reworded stand-in fails here
REAL = ("import React, { useState } from 'react';\n\n"
        "const Nav = () => <nav>Brew Haven</nav>;\n\n"
        "// --- App ---\n"
        "export default function App() {\n"
        "  const [open, setOpen] = useState(false);\n"
        "  return <div onClick={() => setOpen(!open)}><Nav /></div>;\n"
        "}\n")

# ── the placeholder is recognised as a stand-in, so nothing is ever appended under it ────
assert file_mode.is_placeholder(PLACEHOLDER), PLACEHOLDER[:80]
assert not file_mode.is_placeholder(REAL)

merged = file_mode.merge_append("src/App.tsx", PLACEHOLDER, REAL)
assert merged.count("export default") == 1, merged
assert "Building..." not in merged, "the placeholder is replaced, not kept"

# two complete modules also replace rather than concatenate (the model resent the whole file)
again = file_mode.merge_append("src/App.tsx", REAL, REAL.replace("Brew Haven", "Brew Haven Cafe"))
assert again.count("export default") == 1 and "Brew Haven Cafe" in again


class Step:
    def __init__(self, title, instruction="", files=()):
        self.title, self.instruction, self.files = title, instruction, list(files)


ws = Path(tempfile.mkdtemp())
(ws / "src").mkdir()
(ws / "src" / "App.tsx").write_text(PLACEHOLDER, encoding="utf-8")
add_step = Step("Add the hero and menu sections", "Add every section to the page.", ["src/App.tsx"])
# "Add ..." used to turn this into an append step; a module is never appended to
assert not file_mode.is_append_step(ws, add_step, "src/App.tsx")
# and the placeholder still counts as a file the step must write
assert file_mode.applicable(ws, add_step) == ["src/App.tsx"]
# a real .css append step still works as before
(ws / "style.css").write_text(".logo { color: red; }\n" * 3, encoding="utf-8")
assert file_mode.is_append_step(ws, Step("Add the footer rules", "Add more CSS.", ["style.css"]), "style.css")

# ── the engine repairs a file that already has two default exports ───────────────────────
broken = PLACEHOLDER + "\n" + REAL
fixed, dropped = autofix.dedupe_default_export(broken)
assert dropped == 1 and fixed.count("export default") == 1, fixed
assert "Building..." not in fixed and "useState" in fixed, "the LAST (real) export is the one kept"
assert autofix.dedupe_default_export(fixed)[1] == 0, "idempotent"
# a one-line default export is handled too, and a single export is untouched
one = "const App = () => null;\nexport default App\n"
assert autofix.dedupe_default_export(one) == (one, 0)
assert autofix.dedupe_default_export(one + REAL)[1] == 1
# an unbalanced body is never "repaired" into something worse
assert autofix.dedupe_default_export("export default function A() {\nexport default function B() {}\n")[1] == 0

(ws / "src" / "App.tsx").write_text(broken, encoding="utf-8")
assert autofix.fix_file(ws, "src/App.tsx"), "the deterministic pass must repair it with no model call"
assert (ws / "src" / "App.tsx").read_text(encoding="utf-8").count("export default") == 1

# ── the build gate: the engine reads the compiler's own output ───────────────────────────
assert not buildcheck.is_framework(ws), "no package.json: nothing to build"
(ws / "package.json").write_text('{"scripts": {"build": "vite build", "dev": "vite"}}', encoding="utf-8")
assert buildcheck.is_framework(ws)
(ws / "package.json").write_text('{"scripts": {"dev": "vite"}}', encoding="utf-8")
assert not buildcheck.is_framework(ws), "no build script: no build gate"
(ws / "package.json").write_text('{"scripts": {"build": "vite build"}}', encoding="utf-8")

ESBUILD = """  Failed to scan for dependencies from entries:
  C:/Users/x/build/index.html

  X [ERROR] Multiple exports with the same name "default"

    src/App.tsx:175:7:
      175 | export default function App() {
          |        ~~~~~~~
"""
found = buildcheck.findings(ws, ESBUILD)
assert len(found) == 1, found
assert found[0].file == "src/App.tsx" and found[0].line == 175, found[0]
assert "Multiple exports" in found[0].msg and found[0].code == "build" and found[0].sev == "error"

TSC = "src/App.tsx(12,3): error TS2304: Cannot find name 'useEffect'.\n"
f2 = buildcheck.findings(ws, TSC)
assert f2 and f2[0].file == "src/App.tsx" and f2[0].line == 12 and "useEffect" in f2[0].msg, f2

# a file the compiler names but the workspace does not have is never routed to the Coder
assert buildcheck.findings(ws, 'X [ERROR] boom\n\n    src/Ghost.tsx:3:1:\n') == []
assert buildcheck.findings(ws, "some unrelated output") == []
assert len(buildcheck.tail("x" * 5000)) < 2000

# ── the engine runs the gate itself and routes the compiler's errors to the Coder ───────
import agent_core  # noqa: E402


class UI:
    def __init__(self, ws):
        self.current_workspace_path = str(ws)
        self.verify_state = {"ok": False, "rejections": 0, "errors": [], "built": False}
        self._stop_requested = False
        self.logs = []

    def log_terminal(self, m, tag="info"):
        self.logs.append(m)


ui = UI(ws)
buildcheck.run = lambda w, log=None, should_stop=None: (False, ESBUILD, "")
found = agent_core._engine_build(ui, str(ws))
assert [f.file for f in found] == ["src/App.tsx"], found
assert ui.verify_state["built"] is False
assert any("Engine build FAILED" in m for m in ui.logs), ui.logs

ui = UI(ws)
buildcheck.run = lambda w, log=None, should_stop=None: (True, "built in 1.2s", "")
assert agent_core._engine_build(ui, str(ws)) == []
assert ui.verify_state["built"] is True

# no package.json: there is nothing to build and the engine says nothing about building
plain = Path(tempfile.mkdtemp())
ui = UI(plain)
buildcheck.run = lambda w, log=None, should_stop=None: (_ for _ in ()).throw(AssertionError("must not build"))
assert agent_core._engine_build(ui, str(plain)) == [] and ui.verify_state["built"] is False

print("OK test_module_build")
