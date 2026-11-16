"""App shell: action registry, title bar layout, editor guards, view switcher sync."""
import os
import sys
import tempfile
import time
import traceback
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import editor_model as em  # noqa: E402
from actions import Action, Registry, tk_sequence  # noqa: E402

# ── pure logic ─────────────────────────────────────────────────────────────────────────
r = Registry()
r.add(Action("a", "A", "Ctrl+S", lambda: None))
r.add(Action("b", "B", "Ctrl+S", lambda: None))
r.add(Action("c", "C", "", None))
r.menu("X", ["a", "zzz"])
probs = r.problems()
assert any("used by both" in p for p in probs) and any("no handler and no disabled reason" in p for p in probs) \
    and any("unknown action zzz" in p for p in probs), probs
assert tk_sequence("Ctrl+Shift+P") == "<Control-Shift-P>" and tk_sequence("Ctrl+.") == "<Control-period>" \
    and tk_sequence("Ctrl+Shift+.") == "<Control-Shift-greater>" and tk_sequence("Ctrl+Enter") == "<Control-Return>"

d = Path(tempfile.mkdtemp())
(d / "a.txt").write_text("hello\nworld\n", encoding="utf-8")
(d / "bin.dat").write_bytes(b"\x00\x01\x02" * 100)
(d / "big.log").write_text("line\n" * 600_000, encoding="utf-8")            # ~3 MB
doc = em.load(str(d / "a.txt"))
assert not doc.dirty and doc.language == "Plain Text"
doc.edit("hello\nWORLD\n")
assert doc.dirty
em.save(doc)
assert not doc.dirty and (d / "a.txt").read_text(encoding="utf-8") == "hello\nWORLD\n"
time.sleep(0.05)
(d / "a.txt").write_text("changed by an agent\n", encoding="utf-8")
assert doc.disk_changed()                                                   # external change detected
doc2 = em.reload(doc)
assert doc2.text == "changed by an agent\n" and not doc2.disk_changed()
try:
    em.load(str(d / "bin.dat"))
    raise AssertionError("binary file must be refused")
except em.FileRefused as e:
    assert "binary" in str(e)
big = em.load(str(d / "big.log"))
assert big.readonly and "Large file" in big.note and len(big.text) < 300_000
try:
    big.edit("x")
    raise AssertionError("large file must be read-only")
except em.FileRefused:
    pass
assert em.changed_line_numbers("a\nb\nc\n", "a\nB\nc\nd\n") == [2, 4]
assert em.owner_of("backend/server.py", {"backend": ["backend/"], "frontend": ["frontend/"]}) == "backend"
assert "node_modules" in em.IGNORE_DIRS and ".git" in em.IGNORE_DIRS and "dist" in em.IGNORE_DIRS

# ── the real window ────────────────────────────────────────────────────────────────────
import agent  # noqa: E402

app = agent.AgentGUI()
errors = []
app.report_callback_exception = lambda *a: errors.append("".join(traceback.format_exception(*a)))


def pump(n=15):
    for _ in range(n):
        app.update()
        time.sleep(0.03)


app.geometry("1500x900+20+20")
pump(30)
reg = app.registry
assert reg.problems() == [], reg.problems()
for title in reg.menus:                       # every item has a handler or an explicit reason
    for aid in reg.menu_ids(title):
        a = reg.get(aid)
        assert a.handler is not None or a.why, aid
assert {"File", "Edit", "Selection", "View", "Go", "Run", "Terminal", "Help"} == set(reg.menus)
sc = [a.shortcut for a in reg.actions.values() if a.shortcut]
assert len(sc) == len(set(sc))
for key, view in (("Ctrl+1", "AI Agent Mode"), ("Ctrl+2", "Diff View"), ("Ctrl+3", "Model Monitor"),
                  ("Ctrl+4", "Editor"), ("Ctrl+5", "Terminal")):
    assert reg.get(f"view.{view}").shortcut == key

# title bar: logo centred, collapses below 1100, nothing overlaps the logo
tb = app.titlebar
sw = app.winfo_screenwidth()
for w in (900, 1000, 1099, 1100, 1300, 1500, 1700, 2000, 2560):
    if w > sw:
        continue
    app.geometry(f"{w}x800+0+20")
    pump(25)
    tb.relayout()
    pump(8)
    assert tb.logo_center_offset() <= 2, (w, tb.logo_center_offset())
    lx0, lx1 = tb.logo.winfo_rootx(), tb.logo.winfo_rootx() + tb.logo.winfo_width()
    left_end = tb.left.winfo_rootx() + tb.left.winfo_reqwidth()
    right_start = tb.right.winfo_rootx()
    assert left_end <= lx0 and right_start >= lx1, (w, left_end, lx0, lx1, right_start)
    if w < 1100:
        assert tb.stage == "hamburger" and tb.hamburger.winfo_ismapped() and not tb.menubar.winfo_ismapped(), (w, tb.stage)
    if w >= 2000:
        assert tb.stage == "full", (w, tb.stage)
app.geometry("1500x900+20+20")
pump(20)
tb.relayout()

# view switcher <-> menu <-> shortcuts stay in sync
for view in ("Editor", "Terminal", "Model Monitor", "Diff View", "AI Agent Mode"):
    reg.run(f"view.{view}")
    pump(5)
    assert app.current_view == view and tb.active == view
    for n, b in tb.view_buttons.items():
        assert (b.cget("fg_color") != "transparent") == (n == view), (view, n)
# the shortcuts are really bound (firing was checked by hand: Ctrl+4 switches to the Editor)
for key in ("<Control-Key-1>", "<Control-Key-4>", "<Control-Key-5>", "<Control-Shift-P>", "<Control-Key-s>"):
    assert app.bind_all(key.replace("Key-", "")), key
app.show_view("AI Agent Mode")
assert tb.active == "AI Agent Mode"

# status pills moved to the bottom bar
assert app.hdr_state.master is app.footer and app.hdr_agents.master is app.footer

# editor: open, dirty flow, guards
ed = app.editor
ws = Path(app.current_workspace_path)
(ws / "src").mkdir(exist_ok=True)
(ws / "src" / "app.js").write_text("const a = 1;\nfunction f() { return a }\n", encoding="utf-8")
(ws / "blob.bin").write_bytes(b"\x00\xff" * 500)
app.open_file_in_editor(ws / "src" / "app.js")
for _ in range(60):
    pump(2)
    if ed.doc:
        break
assert ed.doc and ed.doc.language == "JavaScript" and not ed.doc.dirty
assert ed.text.tag_ranges("keyword"), "syntax highlighting applied"
ed.text.insert("end", "// edit\n")
pump(8)
assert ed.doc.dirty
asked = []
ed.confirm_unsaved = lambda name: asked.append(name) or None             # user cancels the close
assert ed.close_file() is False and asked == ["app.js"] and ed.doc is not None
assert ed.save() and not ed.doc.dirty
# external change (agent write) is detected and offered
time.sleep(0.05)
(ws / "src" / "app.js").write_text("const b = 2;\n", encoding="utf-8")
assert ed.doc.disk_changed()
ed._external_banner(ed.doc)
pump(3)
assert "changed on disk" in ed.banner_lbl.cget("text")
ed.reload_current()
pump(5)
assert ed.text.get("1.0", "end-1c") == "const b = 2;\n"
# agent lock + changed-line gutter markers
ed.agent_lock("src/app.js")
assert ed.doc.locked_by and "writing this file" in ed.banner_lbl.cget("text")
ed.agent_wrote("src/app.js", "const b = 2;\n", "const b = 2;\nconst c = 3;\n")
assert not ed.doc.locked_by
# binary files are refused with a clear message
app.open_file_in_editor(ws / "blob.bin")
for _ in range(150):
    pump(2)
    if "binary" in ed.banner_lbl.cget("text"):
        break
assert "binary" in ed.banner_lbl.cget("text"), (ed.banner_lbl.cget("text"), errors[:1], ed.docs.keys())
assert str(ws / "blob.bin") not in ed.docs
# find / replace
ed.text.configure(state="normal")
ed.text.delete("1.0", "end")
ed.text.insert("1.0", "one two one")
ed.show_find(True)
ed.find_var.set("one")
ed.repl_var.set("1")
pump(3)
assert ed.find_info.cget("text") == "2 found", ed.find_info.cget("text")
assert ed.replace_all() == 2 and ed.text.get("1.0", "end-1c") == "1 two 1"
st = ed.status_text()
assert "Ln 1, Col" in st and "JavaScript" in st and "UTF-8" in st and ("LF" in st or "CRLF" in st), st
assert errors == [], errors[:2]
app.destroy()
print("app shell tests passed")
