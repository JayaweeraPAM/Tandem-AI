"""Cross-file contracts from the 'modern blog' build: the page never loaded app.js, tabs did not match the data,
script-built classes had no CSS, the modal waited for a class nobody set, random photos, glued hyphenated words.
Run: python tests/test_contracts.py"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import autofix  # noqa: E402
import lint  # noqa: E402
import step_check  # noqa: E402
import write_guard  # noqa: E402

ws = Path(tempfile.mkdtemp())
(ws / "index.html").write_text("""<!DOCTYPE html><html lang="en"><head><title>B</title>
<link rel="stylesheet" href="style.css"></head><body>
<nav class="tabs"><a href="#" data-filter="all" class="tab active">All</a><a href="#" data-filter="tech" class="tab">Tech</a></nav>
<section id="posts" class="posts-grid"></section>
<div id="modal" class="modal hidden"><div class="modal-content"></div></div>
<script>
// Placeholder JavaScript for future functionality
console.log('App script placeholder');
</script>
</body></html>""", encoding="utf-8")
(ws / "style.css").write_text("""@import url('https://fonts.googleapis.com/css_css?family=Work+Sans:wght@400;600&display=swap');
.tabs { display: flex; } .tab { padding: 8px; } .tab.active { color: red; } .posts-grid { display: grid; }
.modal { position: fixed; } .modal.hidden { opacity: 0; } .modal-content { opacity: 0; }
.modal.show .modal-content { opacity: 1; }
""", encoding="utf-8")
(ws / "app.js").write_text("""const posts = [{ title: "A", category: "Technology", snippet: "x" }];
const grid = document.getElementById("posts");
const modal = document.getElementById("modal");
function card(p) { const el = document.createElement("article"); el.className = "post-card"; return el; }
function open(p) { modal.innerHTML = `<div class="article-body">${p.title}</div>`; modal.classList.remove("hidden"); }
const img = "https://picsum.photos/seed/a/400/300";
""", encoding="utf-8")

codes = {}
for f in lint.lint_project(ws):
    codes.setdefault(f.code, []).append(f)
assert codes["js-not-loaded"][0].file == "index.html" and "app.js:" in codes["js-not-loaded"][0].msg
assert {f.msg.split("'")[1] for f in codes["css-missing-class"] if "builds elements" in f.msg} >= {"post-card", "article-body"}
assert any("'.modal.show'" in f.msg and f.file == "app.js" for f in codes["js-state-missing"])
assert not any("googleapis" in f.msg for f in codes.get("js-state-missing", []))      # URLs are not selectors
assert [f.msg.split("'")[1] for f in codes["filter-data"]] == ["tech"] and "app.js:" in codes["filter-data"][0].msg
assert codes["random-image"][0].file == "app.js"
# the step that wrote app.js now fails on what it broke elsewhere
class Step:  # minimal stand-in
    id, title, files, instruction, acceptance_check = "s3", "Write app.js", ["app.js"], "", ""
ok, fails, _ = step_check.check_step(ws, Step(), "a blog")
assert not ok and any("never loaded" in f for f in fails) and any("post-card" in f for f in fails), fails

# placeholder script is refused at write time, and the engine wires the real script in
assert write_guard.PLACEHOLDER_RX.search((ws / "index.html").read_text(encoding="utf-8"))
notes = autofix.wire_scripts(ws)
html = (ws / "index.html").read_text(encoding="utf-8")
assert '<script src="app.js" defer></script>' in html and "placeholder" not in html.lower(), html
assert not [f for f in lint.lint_project(ws) if f.code == "js-not-loaded"] and len(notes) == 2
assert autofix.wire_scripts(ws) == []                                                    # idempotent
(ws / "mod.js").write_text("export const x = 1;\n", encoding="utf-8")
autofix.wire_scripts(ws)
assert '<script src="mod.js" type="module"></script>' in (ws / "index.html").read_text(encoding="utf-8")
(ws / "package.json").write_text("{}", encoding="utf-8")                                 # bundler: hands off
(ws / "other.js").write_text("1;\n", encoding="utf-8")
assert autofix.wire_scripts(ws) == []

# a page that styles itself inline and never links the stylesheet: every CSS fix after that is invisible, so
# the engine folds the inline rules into style.css (last, where they still win) and links it
ws_css = Path(tempfile.mkdtemp())
(ws_css / "style.css").write_text(":root { --bg: #fff; }\n.hero { padding: 1rem; }\n", encoding="utf-8")
(ws_css / "index.html").write_text(
    "<!doctype html>\n<html data-theme=\"light\">\n<head>\n<title>t</title>\n"
    "<link rel=\"stylesheet\" href=\"https://fonts.googleapis.com/css_css?family=X\">\n"
    "<style>\n.hero { padding: 4rem; }\nnav a { padding: .75rem 0; }\n</style>\n</head>\n"
    "<body><div class=\"hero\">hi</div></body>\n</html>\n", encoding="utf-8")
notes = autofix.wire_styles(ws_css)
html_css, css_css = (ws_css / "index.html").read_text(encoding="utf-8"), (ws_css / "style.css").read_text(encoding="utf-8")
assert len(notes) == 2 and "<style" not in html_css.lower(), (notes, html_css)
assert '<link rel="stylesheet" href="style.css">' in html_css and "</head>" in html_css
assert "nav a" in css_css and css_css.count(".hero") == 1 and "4rem" in css_css, css_css   # merged, the inline value winning
assert "fonts.googleapis.com" in html_css, "a remote stylesheet is not one of the project's files"
assert autofix.wire_styles(ws_css) == []                                         # idempotent
(ws_css / "package.json").write_text("{}", encoding="utf-8")                     # bundler: hands off
(ws_css / "extra.css").write_text("b{color:red}\n", encoding="utf-8")
assert autofix.wire_styles(ws_css) == []

# content the stylesheet hides that nothing ever reveals: the sections render blank and no browser check can
# tell you why. A class the script does know about, and a hiding rule for a class the page never uses, are fine.
ws_hid = Path(tempfile.mkdtemp())
(ws_hid / "index.html").write_text(
    '<!doctype html><html><head><link rel="stylesheet" href="style.css"></head><body>'
    '<section class="fade-in"><h2>Our story</h2></section><div class="nav-overlay">menu</div>'
    '<script src="script.js"></script></body></html>', encoding="utf-8")
(ws_hid / "style.css").write_text(
    ".fade-in { opacity: 0; transition: opacity .6s; }\n.fade-in.visible { opacity: 1; }\n"
    ".nav-overlay { opacity: 0; }\n.nav-overlay.open { opacity: 1; }\n.dead { opacity: 0; }\n", encoding="utf-8")
(ws_hid / "script.js").write_text('document.querySelector(".nav-overlay").classList.add("open");\n', encoding="utf-8")
hidden = [f for f in lint.lint_project(ws_hid, final=True) if f.code == "css-hidden-forever"]
assert [f.file for f in hidden] == ["style.css"] and "'fade-in'" in hidden[0].msg, [f.msg for f in hidden]
assert "nav-overlay" not in hidden[0].msg and "dead" not in hidden[0].msg
assert "css-hidden-forever" in step_check.COVERAGE_CODES, "only once the stylesheet is final in the plan"

# non-breaking hyphens become real hyphens, not glued words
assert autofix.sanitize("self‑discipline, heart‑healthy, eco­friendly")[0] == \
    "self-discipline, heart-healthy, ecofriendly"
print("cross-file contract tests passed")

# ── Northwind build ───────────────────────────────────────────────────────────────────────────
# 1. the crash: an event field named 'kind' (plan_change, terminal errors) collided with push()'s parameter
import webbridge  # noqa: E402
q = webbridge.EventQueue()
d = webbridge.WebDelegate(q, workspace=str(ws))
d.log_plan_change("add_step", "Planner added s8: polish")          # raised TypeError and ended the run
q.push("term", text="boom", kind="err")
q.push("x", type="not the type")                                     # a payload can never overwrite the type
evs = q.drain()
assert [e["type"] for e in evs] == ["plan_change", "term", "x"] and evs[0]["kind"] == "add_step", evs

# 2. the Planner's items must reach the data array (an empty `projects = []` passed before)
items = [{"title": t, "category": "Residential"} for t in
         ("Strandvejen Villa", "Nyhavn Loft", "Carlsberg Byen Offices", "Amager Strandpark Pavilion",
          "Frederiksberg Townhouse", "Kastellet Archive Restoration")]
plan_like = type("P", (), {"site_content": {"items": items}, "steps": []})()
data_step = "Add project data array and render grid"
assert step_check.check_content_items("const projects = [];", {"items": items}, data_step)
partial = "const projects=[" + ",".join(f'{{title:"{i["title"]}"}}' for i in items[:2]) + "];"
assert "2 of the Planner's 6" in step_check.check_content_items(partial, {"items": items}, data_step)[0]
full = "const projects=[" + ",".join(f'{{title:"{i["title"]}"}}' for i in items) + "];"
assert step_check.check_content_items(full, {"items": items}, data_step) == []
assert step_check.check_content_items("const x = 1;", {"items": items}, "Add dark-mode toggle") == []  # not a data step

# 3. theme classes: with engine themes ([data-theme] in CSS) a 'dark' toggle is a warning, never a demand for .dark CSS
ws2 = Path(tempfile.mkdtemp())
(ws2 / "index.html").write_text('<!DOCTYPE html><html><head><link rel="stylesheet" href="style.css"></head>'
                                '<body><button id="t">T</button><script src="script.js" defer></script></body></html>',
                                encoding="utf-8")
(ws2 / "style.css").write_text(':root[data-theme="dark"] { --bg: #000; }\nbody { color: red; }\n', encoding="utf-8")
(ws2 / "script.js").write_text("document.getElementById('t').addEventListener('click', () => "
                               "document.documentElement.classList.toggle('dark'));\n", encoding="utf-8")
f2 = lint.lint_project(ws2)
assert not [f for f in f2 if f.code == "js-class-unused"], [f.msg for f in f2]
assert any(f.code == "js-theme" and f.sev == "warn" for f in f2)
print("northwind regression tests passed")
