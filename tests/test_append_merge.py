"""Appending to a file must not duplicate what is already there, and the lint must see it when it does.

The fixtures are the real output of build-20261118-093721, where four copies of the script and a
second <nav> after </html> made it through.

Run: python tests/test_append_merge.py
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["APPDATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import file_mode  # noqa: E402
import lint  # noqa: E402

READY_1 = """document.addEventListener('DOMContentLoaded', () => {
  // Cart functionality
  let cartCount = 0;
  const cartCountEl = document.getElementById('cartCount');
  document.querySelectorAll('.btn-add-cart').forEach(btn => {
    btn.addEventListener('click', () => {
      cartCount++;
      if (cartCountEl) cartCountEl.textContent = cartCount;
    });
  });
});
"""

# the same script resent with other names, other comments, one extra line - what a model sends
# when an "add interactive behavior" step asks it to extend script.js
READY_2 = """// script.js - Brew Haven
document.addEventListener('DOMContentLoaded', () => {
  // Cart Functionality
  let count = 0;
  const badge = document.getElementById('cartCount');
  document.querySelectorAll('.btn-add-cart').forEach(button => {
    button.addEventListener('click', () => {
      count++;
      if (badge) badge.textContent = count;
      button.textContent = 'Added!';
    });
  });
});
"""

NEW_FEATURE = """const themeToggle = document.getElementById('themeToggle');
if (themeToggle) {
  themeToggle.addEventListener('click', () => {
    const next = document.documentElement.dataset.theme === 'light' ? 'dark' : 'light';
    document.documentElement.dataset.theme = next;
    localStorage.setItem('theme', next);
  });
}
"""

# ── JS: a resent copy is dropped, genuinely new code is kept ────────────────────────────
merged = file_mode.merge_append("script.js", READY_1, READY_2)
assert merged == READY_1, "a second DOMContentLoaded copy must not be appended"

merged = file_mode.merge_append("script.js", READY_1, NEW_FEATURE)
assert "themeToggle" in merged and merged.count("DOMContentLoaded") == 1
assert merged.count("btn-add-cart") == 1

# byte-identical code is dropped too
assert file_mode.merge_append("script.js", READY_1, READY_1) == READY_1

# unparseable new code is still appended rather than silently lost
odd = "function broken( {\n"
assert odd.strip() in file_mode.merge_append("script.js", READY_1, odd)

# ── HTML: appended markup goes inside <body>, never after </html> ───────────────────────
PAGE = """<!DOCTYPE html>
<html lang="en">
<head><title>Brew Haven</title></head>
<body>
  <header class="site-header"><a class="logo" href="#top">Brew Haven</a></header>
  <main><h1>Sip Something Extraordinary</h1></main>
</body>
</html>
"""
NAV = '<nav id="mainNav" class="site-nav"><a class="nav-link" href="#menu">Menu</a></nav>'
page2 = file_mode.merge_append("index.html", PAGE, NAV)
assert page2.index(NAV) < page2.index("</body>"), "appended markup must land inside <body>"
assert page2.strip().endswith("</html>")
# the same element again is not added a second time
assert file_mode.merge_append("index.html", page2, NAV) == page2

# ── CSS still merges rule-wise, as before ───────────────────────────────────────────────
css = ".hero {\n  padding: 96px 0;\n}\n"
assert file_mode.merge_append("style.css", css, css) == css
assert ".menu-grid" in file_mode.merge_append("style.css", css, ".menu-grid {\n  display: grid;\n}\n")

# ── the lint reports all three defects when they do reach disk ──────────────────────────
ws = Path(tempfile.mkdtemp())
(ws / "index.html").write_text(
    PAGE.replace("</html>", "</html>\n" + NAV) .replace(
        "<main>", '<main><div class="card-image" style="background: linear-gradient(135deg, var(--accent), var(--primary));"></div>'),
    encoding="utf-8")
(ws / "style.css").write_text(":root {\n  --accent: #d98c3f;\n}\n.site-header { color: var(--accent); }\n"
                              ".logo { font-weight: 700; }\n.site-nav { display: flex; }\n"
                              ".nav-link { color: var(--accent); }\n.card-image { height: 200px; }\n",
                              encoding="utf-8")
(ws / "script.js").write_text(READY_1 + "\n" + READY_2, encoding="utf-8")
codes = {}
for f in lint.lint_project(ws, final=True):
    codes.setdefault(f.code, []).append(f)
assert "html-after-end" in codes, "markup after </html> must be reported"
assert any("--primary" in (f.msg if hasattr(f, "msg") else str(f)) for f in codes.get("css-var", [])), \
    "an undefined token used in an inline style must be reported"
assert "js-duplicate" in codes, "a second DOMContentLoaded handler must be reported"

# a clean project reports none of the three
ws2 = Path(tempfile.mkdtemp())
(ws2 / "index.html").write_text(PAGE, encoding="utf-8")
(ws2 / "style.css").write_text(":root { --accent: #d98c3f; }\n.site-header { color: var(--accent); }\n"
                               ".logo { font-weight: 700; }\n", encoding="utf-8")
(ws2 / "script.js").write_text(READY_1, encoding="utf-8")
clean = {f.code for f in lint.lint_project(ws2, final=True)}
assert not ({"html-after-end", "js-duplicate"} & clean), clean

print("OK test_append_merge")
