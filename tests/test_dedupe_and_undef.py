"""The engine repairs duplicate CSS rules itself, and a script that throws on load is reported.

Fixtures are from build-20261118-105820, where style.css grew to 1544 lines with 88 repeated rules
(four copies of .logo) and script.js died at its first undeclared name, so nothing on the page ran.

Run: python tests/test_dedupe_and_undef.py
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["APPDATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import autofix  # noqa: E402
import file_mode  # noqa: E402
import fixer  # noqa: E402
import lint  # noqa: E402
import motion_web  # noqa: E402
import write_guard  # noqa: E402

CSS = """/* ── Header ── */
.site-header {
  position: sticky;
  padding: 16px 0;
}

.logo {
  color: red;
  font-weight: 700;
}

.hero {
  min-height: 56vh;
}

@media (max-width: 767px) {
  .logo { font-size: 14px; }
}

/* ── Custom Component Classes ── */
.logo {
  color: blue;
  font-size: 20px;
}

.site-header {
  padding: 24px 0;
  z-index: 100;
}
"""

# ── dedupe: one rule per selector, last value wins, position of the last copy ────────────
out, n = autofix.dedupe_css(CSS)
assert n == 2, n
assert out.count(".logo {") == 2, "the @media override must survive"  # top-level + media
assert "color: blue" in out and "color: red" not in out, "the later value wins, as the cascade had it"
assert "font-weight: 700" in out, "a declaration only the earlier copy had is kept"
assert "position: sticky" in out and "padding: 24px 0" in out and "padding: 16px 0" not in out
assert write_guard.truncation_problem("style.css", out) == "", out
assert autofix.dedupe_css(out)[1] == 0, "must be idempotent"

# a section comment belongs to the gap, not to the selector
assert "/* ── Custom Component Classes ── */" in out
# and a stylesheet with nothing to merge is returned untouched
clean = ".a { color: red; }\n.b { color: blue; }\n"
assert autofix.dedupe_css(clean) == (clean, 0)
# broken input is never "fixed" into something worse
assert autofix.dedupe_css(".a { color: red;\n")[1] == 0

# ── the append path no longer creates them in the first place ───────────────────────────
merged = file_mode.merge_append("style.css", ".logo {\n  color: red;\n}\n", ".logo {\n  color: blue;\n}\n")
assert merged.count(".logo") == 1 and "color: blue" in merged and "color: red" not in merged
grown = file_mode.merge_append("style.css", ".logo {\n  color: red;\n}\n", ".hero {\n  padding: 96px;\n}\n")
assert ".hero" in grown and ".logo" in grown

# ── js-undef: the four names that killed the real script ────────────────────────────────
JS = """const btn = document.querySelector('.theme-toggle');
btn.addEventListener('click', () => { document.body.classList.toggle('dark'); });

if (mobileMenuBtn && siteNav) {
  navLinks.forEach(link => link.addEventListener('click', () => {}));
}
htmlElement.dataset.theme = 'dark';
"""
names = [n for n, _ln in lint.undefined_identifiers(JS)]
assert names == ["mobileMenuBtn", "siteNav", "navLinks", "htmlElement"], names

# no false positives on ordinary code: globals, params, destructuring, classes, methods, keys
OK_JS = """const { animate, inView, stagger } = Motion;
let count = 0;
function bump(by = 1) { count += by; return count; }
class Cart { constructor(items) { this.items = items; } get size() { return this.items.length; } }
document.querySelectorAll('.btn').forEach((el, i) => { el.dataset.index = i; bump(); });
const cfg = { threshold: 0.3, rootMargin: '0px' };
new IntersectionObserver((entries) => entries.forEach(e => e.target.classList.add('in')), cfg);
try { JSON.parse(localStorage.getItem('cart') || '[]'); } catch (err) { console.warn(err); }
setTimeout(() => window.scrollTo({ top: 0, behavior: 'smooth' }), 100);
const label = `count is ${count}`;
"""
assert lint.undefined_identifiers(OK_JS) == [], lint.undefined_identifiers(OK_JS)
# a name only mentioned inside a string or comment is not a use
assert lint.undefined_identifiers("// uses ghostVar\nconst s = 'ghostVar';\n") == []

# ── the whole project view: a broken script is an error, a repaired sheet is clean ──────
ws = Path(tempfile.mkdtemp())
(ws / "index.html").write_text(
    '<!DOCTYPE html><html lang="en"><head><title>T</title><link rel="stylesheet" href="style.css"></head>'
    '<body><header class="site-header"><a class="logo" href="#">L</a></header>'
    '<main><h1>Hi</h1></main><script src="script.js" defer></script></body></html>', encoding="utf-8")
(ws / "style.css").write_text(out, encoding="utf-8")
(ws / "script.js").write_text(JS, encoding="utf-8")
found = {f.code: f for f in lint.lint_project(ws, final=True)}
assert "js-undef" in found and "css-dup-selector" not in found, list(found)
assert found["js-undef"].sev == "error", "a page that throws on load must fail the step"

# a duplicate that is still on disk is a WARNING, never an error: the engine repairs it in code, so
# failing the step on it just burns the model's retries (it cost one run 30 minutes and 4 dead steps)
(ws / "style.css").write_text(CSS, encoding="utf-8")
dups = [f for f in lint.lint_project(ws, final=True) if f.code == "css-dup-selector"]
assert dups and all(f.sev == "warn" for f in dups), dups
assert autofix.fix_file(ws, "style.css"), "the deterministic pass must merge them without a model call"
assert not [f for f in lint.lint_project(ws, final=True) if f.code == "css-dup-selector"]

# ── the Motion tag is the engine's, whatever build the model wrote ──────────────────────
page = ('<!DOCTYPE html><html><head><title>T</title>'
        '<script src="https://cdn.jsdelivr.net/npm/motion@10.16.4/dist/motion.js"></script>'
        '</head><body><script src="script.js"></script></body></html>')
(ws / "index.html").write_text(page, encoding="utf-8")
notes = motion_web.wire(ws)
fixed = (ws / "index.html").read_text(encoding="utf-8")
assert notes and motion_web.CDN_SRC in fixed and "motion@10.16.4" not in fixed, fixed
assert fixed.count("<script") == 2, "the tag is replaced, not added next to the old one"
assert motion_web.wire(ws) == [], "already pinned: nothing to do"
# the prompt must not hand out selectors to copy verbatim
assert ".project-card" not in motion_web.CODER_BLOCK and "SECTION_SELECTOR" in motion_web.CODER_BLOCK

# ── a fix reply that replaces text with itself changes nothing and is dropped ───────────
same = ".logo {\n  color: red;\n}"
noop = f"<<<EDIT style.css>>>\n<<<SEARCH\n{same}\n=====\n{same}\n>>>\n"
assert fixer.drop_noop_edits(fixer.parse_edits(noop, "style.css")) == []
real = f"<<<EDIT style.css>>>\n<<<SEARCH\n{same}\n=====\n.logo {{\n  color: blue;\n}}\n>>>\n"
assert len(fixer.drop_noop_edits(fixer.parse_edits(real, "style.css"))) == 1
# an append block (empty SEARCH) is never dropped
app = "<<<EDIT style.css>>>\n<<<SEARCH\n\n=====\n.new { color: red; }\n>>>\n"
assert len(fixer.drop_noop_edits(fixer.parse_edits(app, "style.css"))) == 1

# anonymous function expressions declare their parameters (a to-do app's `forEach(function (task, i) {...})`
# was reported as "'task' is used here but never declared")
import lint as _lint  # noqa: E402
assert _lint.undefined_identifiers("(function () {\n  tasks.forEach(function (task, i) { show(task.text, i); });\n"
                                   "  const tasks = [];\n  const show = () => 0;\n})();") == []
assert _lint.undefined_identifiers("list.map(function* (x) { yield y; });")[0][0] in ("list", "y")
# nested template literals: the markup inside is text, the ${...} inside is code
_nested = ("const p = {id: 1};\nconst on = true;\nconst html = `<div class=\"card\">${on ? `<button data-id=\"${p.id}\" "
           "aria-label=\"Add\">+</button>` : ''}</div>`;\nconst bad = `${missing}`;")
assert _lint.undefined_identifiers(_nested) == [("missing", 4)], _lint.undefined_identifiers(_nested)
assert "toast" not in _lint._created_classes("el.className = `toast toast-${type}`;") - {"toast"}

print("OK test_dedupe_and_undef")
