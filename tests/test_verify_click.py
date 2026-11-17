"""A hamburger covered by another element must be reported as a failed check naming the cover, fast,
never as a 30 s crash of the whole verification. Run: python tests/test_verify_click.py (needs Playwright)."""
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import verifier  # noqa: E402

ws = Path(tempfile.mkdtemp())
(ws / "index.html").write_text("""<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Kiln</title>
<link rel="stylesheet" href="style.css"></head><body>
<header class="site-header"><button id="hamburger" class="hamburger" aria-label="Toggle menu" aria-expanded="false"
 aria-controls="primaryNav">Menu</button>
<nav id="primaryNav" class="nav"><a href="#about">About</a></nav></header>
<main><h1>Kiln Coffee</h1><section id="about"><h2>About</h2><p>We roast on Tuesdays.</p></section></main>
<script src="script.js"></script></body></html>""", encoding="utf-8")
# the closed drawer is a full-screen fixed layer ON TOP of the header: it swallows every click
(ws / "style.css").write_text(""":root{--bg:#1c1410;--text:#f3e6d8}
body{margin:0;background:var(--bg);color:var(--text)}
.hamburger{position:relative;z-index:1;min-width:44px;min-height:44px}
.nav{position:fixed;inset:0;z-index:50;opacity:0}
.nav.is-open{opacity:1}
@media (min-width:768px){.hamburger{display:none}.nav{position:static;opacity:1}}""", encoding="utf-8")
(ws / "script.js").write_text("""const b=document.getElementById('hamburger'),n=document.getElementById('primaryNav');
b.addEventListener('click',()=>{const o=n.classList.toggle('is-open');b.setAttribute('aria-expanded',String(o));});""",
                              encoding="utf-8")
t0 = time.time()
rep = verifier.verify(ws, "landing page", viewports=(375,))
took = time.time() - t0
assert not rep.error, rep.error
bad = [r for r in rep.failures() if "clickable" in r.check]
assert bad, rep.table()
assert "covered by <nav#primaryNav.nav>" in bad[0].detail, bad[0].detail
assert took < 25, f"a blocked click must fail fast, took {took:.1f}s"
print(f"verify click tests passed ({took:.1f}s): {bad[0].detail[:90]}")
