"""Structure checks: a landmark whose children stack, a selector written twice, and Motion One wiring.

The fixtures come from build-20261118-101904, where the header rendered as three stacked rows and
half the stylesheet was a second copy of the other half.

Run: python tests/test_layout_structure.py
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["APPDATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import lint  # noqa: E402
import motion_web  # noqa: E402

HEADER = """  <header class="site-header">
    <a href="#top" class="logo">Brew Haven</a>
    <nav class="main-nav">
      <a href="#menu" class="nav-link">Menu</a>
    </nav>
    <div class="header-actions">
      <button class="theme-toggle">T</button>
    </div>
  </header>
"""
PAGE = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="utf-8"><title>Brew Haven</title><link rel="stylesheet" href="style.css"></head>
<body>
%s
  <main><h1>Welcome to Brew Haven</h1></main>
  <script src="script.js" defer></script>
</body>
</html>
"""
BASE_CSS = """:root { --accent: #d98c3f; --space-3: 24px; }
.logo { font-weight: 700; color: var(--accent); }
.main-nav { display: flex; gap: var(--space-3); }
.nav-link { color: var(--accent); }
.header-actions { display: flex; align-items: center; }
.theme-toggle { background: none; border: none; }
"""


def codes(html, css, js="const x = 1;\n"):
    ws = Path(tempfile.mkdtemp())
    (ws / "index.html").write_text(html, encoding="utf-8")
    (ws / "style.css").write_text(css, encoding="utf-8")
    (ws / "script.js").write_text(js, encoding="utf-8")
    out = {}
    for f in lint.lint_project(ws, final=True):
        out.setdefault(f.code, []).append(f)
    return out, ws


# ── the header from the screenshot: flex on the children, none on the header itself ─────
stacked = BASE_CSS + ".site-header { position: sticky; top: 0; padding: 24px 0; }\n"
found, _ = codes(PAGE % HEADER, stacked)
assert "layout-stacked" in found, "a header whose children stack must be reported"
assert "header" in found["layout-stacked"][0].msg

# ── the fix: the header is the row ───────────────────────────────────────────────────────
fixed = BASE_CSS + ".site-header { display: flex; align-items: center; justify-content: space-between; }\n"
found, _ = codes(PAGE % HEADER, fixed)
assert "layout-stacked" not in found, found.get("layout-stacked")

# ── the container pattern (one wrapper child) is fine, and so is a short landmark ────────
wrapped = PAGE % ('  <header class="site-header"><div class="container">' + HEADER + "</div></header>\n")
found, _ = codes(wrapped, stacked + ".container { display: flex; }\n")
assert "layout-stacked" not in found, found.get("layout-stacked")

# ── the same selector twice: reported; inside a media query: not ────────────────────────
dup = fixed + ".logo {\n  color: #fff;\n  font-weight: 400;\n}\n"
found, _ = codes(PAGE % HEADER, dup)
assert "css-dup-selector" in found and ".logo" in found["css-dup-selector"][0].msg
assert "color" in found["css-dup-selector"][0].msg

responsive = fixed + "@media (max-width: 768px) {\n  .logo { font-weight: 400; }\n}\n"
found, _ = codes(PAGE % HEADER, responsive)
assert "css-dup-selector" not in found, "a media-query override is not a duplicate"

# a second rule that sets DIFFERENT properties is an addition, not a clash
extra = fixed + ".logo { letter-spacing: 1px; }\n"
found, _ = codes(PAGE % HEADER, extra)
assert "css-dup-selector" not in found

# ── Motion One ──────────────────────────────────────────────────────────────────────────
MOTION_JS = """const { animate, inView, stagger } = Motion;
inView('.menu-section', (info) => {
  animate(info.target, { opacity: [0, 1] }, { duration: 0.5 });
});
"""
assert motion_web.uses_motion(MOTION_JS) and not motion_web.uses_motion("const a = 1;")

# the lint notices the calls with no library tag
found, ws = codes(PAGE % HEADER, fixed, MOTION_JS)
assert "motion-missing" in found, "Motion calls with no <script> tag must be reported"

# and the engine wires it, into <head>, exactly once
notes = motion_web.wire(ws)
assert notes and "Motion" in notes[0]
page = (ws / "index.html").read_text(encoding="utf-8")
assert motion_web.has_tag(page) and page.index(motion_web.CDN_SRC) < page.index("</head>")
assert motion_web.wire(ws) == [], "wiring twice must not add a second tag"
assert page.count("motion@") == 1

# a page that does not use it is left alone
_, ws2 = codes(PAGE % HEADER, fixed, "const x = 1;\n")
assert motion_web.wire(ws2) == [] and not motion_web.has_tag((ws2 / "index.html").read_text(encoding="utf-8"))

# the Coder only gets the guidance where it applies
assert "inView" in motion_web.coder_block("script.js") and motion_web.coder_block("style.css") == ""

print("OK test_layout_structure")
