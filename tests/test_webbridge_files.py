"""Web bridge files/diff/terminal: tree, read (workspace-only), record -> diff -> reject restores,
terminal output streams as events. Run: python tests/test_webbridge_files.py"""
import os
import sys
import tempfile
import time

tmp = tempfile.mkdtemp()
os.environ["APPDATA"] = tmp
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import webbridge  # noqa: E402

ws = os.path.join(tmp, "ws")
os.makedirs(os.path.join(ws, "css"))
os.makedirs(os.path.join(ws, "node_modules", "x"))
open(os.path.join(ws, "index.html"), "w").write("<h1>hi</h1>\n")
open(os.path.join(ws, "css", "style.css"), "w").write("a{}\n")
api = webbridge.Api(workspace=ws)

paths = [f["path"] for f in api.files()]
assert "index.html" in paths and "css" in paths and "css/style.css" in paths
assert not any(p.startswith("node_modules") for p in paths)
assert api.read_file("css/style.css")["text"].strip() == "a{}"
assert not api.read_file("../outside.txt")["ok"]          # never leaves the workspace

# the agent edits one file and creates another
api.ui.record_change(os.path.join(ws, "index.html"), "<h1>hi</h1>\n", "<h1>hello</h1>\n")
open(os.path.join(ws, "index.html"), "w").write("<h1>hello</h1>\n")
api.ui.record_change(os.path.join(ws, "app.js"), None, "x()\n")
open(os.path.join(ws, "app.js"), "w").write("x()\n")
ch = {c["path"]: c for c in api.changes()}
assert ch["index.html"]["added"] == 1 and ch["index.html"]["removed"] == 1 and ch["app.js"]["new"]
d = api.diff("index.html")
assert [r["k"] for r in d["rows"]][:3] == ["hunk", "del", "add"]

api.decide_change("index.html", False)                     # reject -> original restored
assert open(os.path.join(ws, "index.html")).read() == "<h1>hi</h1>\n"
api.decide_change("*", False)                              # reject a new file -> removed
assert not os.path.exists(os.path.join(ws, "app.js"))
assert all(c["status"] == "rejected" for c in api.changes())

assert api.save_file("notes.txt", "ok")["ok"] and open(os.path.join(ws, "notes.txt")).read() == "ok"

api.terminal_run("echo tandem-term")
out, done = [], False
for _ in range(100):
    for e in api.events()["events"]:
        if e["type"] == "term":
            out.append(e["text"])
        done = done or e["type"] == "term_done"
    if done:
        break
    time.sleep(0.05)
assert done and any("tandem-term" in t for t in out), out
assert isinstance(api.monitor()["events"], list)
# settings sheet: a saved key is reported as present, never returned
import json  # noqa: E402
import secrets_store  # noqa: E402
_store = {}
secrets_store.set_key = lambda pid, k: _store.__setitem__(pid, k)
secrets_store.has_key = lambda pid: pid in _store
secrets_store.delete_key = lambda pid: _store.pop(pid, None)
assert api.set_key("groq", "gsk_TESTSECRET123")["ok"]
blob = json.dumps(api.settings_get())
assert "gsk_TESTSECRET123" not in blob
assert [p for p in api.settings_get()["providers"] if p["id"] == "groq"][0]["has_key"]
assert api.set_wallpaper({"preset": "Aurora", "evil": 1})["preset"] == "Aurora"
print("web bridge file tests passed")
