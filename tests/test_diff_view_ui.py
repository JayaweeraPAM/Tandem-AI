"""Live diff with Accept / Reject. Real tools writing through the real UI. Needs a display."""
import json
import os
import sys
import tempfile
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
os.environ["USERPROFILE"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import customtkinter as ctk  # noqa: E402
import agent  # noqa: E402
import tools  # noqa: E402
from diff_view import build_diff  # noqa: E402

# ── pure diff ──────────────────────────────────────────────────────────────────
rows, add, rem = build_diff("a\nb\nc\n", "a\nB\nc\nd\n")
assert (add, rem) == (2, 1), (add, rem)
assert [r[0] for r in rows if r[0] in ("add", "del")] == ["del", "add", "add"]
rows, add, rem = build_diff(None, "x\ny\n")                       # brand-new file
assert (add, rem) == (2, 0) and all(r[0] in ("add", "hunk") for r in rows)
assert build_diff("same\n", "same\n") == ([], 0, 0)

a = agent.AgentGUI()
res = {}
ws = Path(a.current_workspace_path)


import write_guard  # noqa: E402
write_guard.check_write = lambda *a, **k: ""      # this test is about diffs, not the write guard


def write(name, content):
    return tools.execute_tool(json.dumps({"tool": "write_file", "path": name, "content": content}), a)


def tags_used():
    tb = a.diff_panel.box._textbox
    return {t: bool(tb.tag_ranges(t)) for t in ("add", "del", "hunk", "gutter")}


def go():
    P = a.diff_panel
    # 1. a new file appears live as a change, selected automatically
    assert write("index.html", "<h1>Hi</h1>\n<p>one</p>\n").startswith("Written")
    a.update()
    ch = P.changes[str(ws / "index.html")]
    res["new"] = (ch.is_new, ch.added, ch.removed, ch.status, P.selected == ch.path)
    res["badge_new"] = "1 change" in a.tl_changes.cget("text") and "pending" in a.tl_changes.cget("text")
    res["tags"] = tags_used()
    res["rows_text"] = "<h1>Hi</h1>" in P.box.get("1.0", "end")

    # 2. the agent edits it again before review: still ONE change, diff against the ORIGINAL
    write("index.html", "<h1>Hi</h1>\n<p>two</p>\n<footer/>\n")
    a.update()
    res["same_entry"] = (len(P.changes), P.changes[str(ws / "index.html")].before)

    # 3. a second file that existed before is a modification
    (ws / "style.css").write_text("body{margin:0}\n", encoding="utf-8")
    write("style.css", "body{margin:0;padding:0}\n")
    a.update()
    css = P.changes[str(ws / "style.css")]
    res["modified"] = (css.is_new, css.added, css.removed)
    res["tags_mod"] = tags_used()                 # css is selected (follow live): has a removed line

    # 4. reject: new file is deleted, modified file restored to what it was
    P.reject(str(ws / "index.html"))
    P.reject(str(ws / "style.css"))
    a.update()
    res["rejected"] = (not (ws / "index.html").exists(), (ws / "style.css").read_text(encoding="utf-8"),
                       P.changes[str(ws / "index.html")].status, P.changes[str(ws / "style.css")].status)
    res["buttons_off"] = str(P.accept_btn.cget("state")) == "disabled"

    # 5. a write after a decision starts a fresh pending change; accept keeps the file
    write("index.html", "<h1>Again</h1>\n")
    a.update()
    again = P.changes[str(ws / "index.html")]
    res["fresh"] = (again.status, again.is_new)
    P.accept(str(ws / "index.html"))
    res["accepted"] = ((ws / "index.html").exists(), again.status)

    # 6. accept all / reject all
    write("a.js", "1\n")
    write("b.js", "2\n")
    a.update()
    res["pending_before"] = len(P.pending())
    P.reject_all()
    res["reject_all"] = (len(P.pending()), (ws / "a.js").exists(), (ws / "b.js").exists())
    write("c.js", "3\n")
    P.accept_all()
    res["accept_all"] = (len(P.pending()), (ws / "c.js").exists())

    # 7. file explorer marks written files; summary line; Clear
    a.refresh_file_tree()
    a.update()
    labels = [str(w.cget("text")) for w in _walk(a.file_tree) if isinstance(w, ctk.CTkLabel)]
    res["tree_dot"] = labels.count("●") >= 1
    res["summary"] = P.summary.cget("text")
    P.clear()
    a.update()
    res["cleared"] = (len(P.changes), P.summary.cget("text"))
    a.destroy()


def _walk(w):
    yield w
    for c in w.winfo_children():
        yield from _walk(c)


a.after(800, go)
a.update()
a.mainloop()
print(res)
assert res["new"] == (True, 2, 0, "pending", True), res
assert res["badge_new"] and res["tags"] == {"add": True, "del": False, "hunk": True, "gutter": True}, res
assert res["rows_text"] and all(res["tags_mod"].values()), res
assert res["same_entry"] == (1, None), res
assert res["modified"] == (False, 1, 1), res
assert res["rejected"] == (True, "body{margin:0}\n", "rejected", "rejected"), res
assert res["buttons_off"], res
assert res["fresh"] == ("pending", True) and res["accepted"] == (True, "accepted"), res
assert res["pending_before"] == 2 and res["reject_all"] == (0, False, False), res
assert res["accept_all"] == (0, True) and res["tree_dot"], res
assert "files" in res["summary"] and res["cleared"] == (0, "No changes yet"), res
print("diff view UI test passed")
