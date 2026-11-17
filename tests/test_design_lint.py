"""Replays the Kiln Coffee defects in a real browser: the design lint flags each one, and a corrected page passes.
Run: python tests/test_design_lint.py (needs Playwright + Chromium)."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from PIL import Image  # noqa: E402

import verifier  # noqa: E402

NEEDS = [{"id": "hero"}, {"id": "card-1"}, {"id": "card-2"}, {"id": "card-3"}]
LONG = ("Kiln roasts small batches every Tuesday on Ember Lane, sourcing from three farms we visit each year, and we "
        "share every lot's story, altitude, process and tasting notes so you know exactly what is in your cup today.")

# ── the defective page: exactly what the run produced ──────────────────────────────────────────────────────────
BAD_HTML = f"""<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Kiln</title>
<link rel="stylesheet" href="style.css"></head><body>
<header><a href="#">Kiln Coffee Roasters and Bar</a><nav><a href="#menu">Menu</a> <a href="#about">About</a></nav></header>
<main>
<section class="hero"><h1>Small-batch coffee</h1><p>Roasted on Tuesdays.</p><a href="#menu">See the menu</a></section>
<section id="menu"><h2>Menu</h2><div class="cards"><div class="ph"></div><div class="ph"></div><div class="ph"></div></div></section>
<section id="about"><h2>About</h2><p>{LONG}</p></section>
</main><footer><p>12 Ember Lane</p></footer></body></html>"""
BAD_CSS = """body{margin:0;font-family:'Playfair Display',serif;background:#1a1210;color:#f3e6d8}
header{display:flex;justify-content:space-between;padding:8px;width:180px;background:#2a1d15}
header a:first-child{font-size:22px}
.hero{margin-top:48px;background:#d98c3f;color:#fff;text-align:center;padding:40px}
.hero h1,.hero p{color:#fff}
#menu h2{margin-bottom:160px}
#about h2{margin-bottom:12px}
#about p{width:100%}
main{max-width:1600px}
.cards{display:flex;gap:16px}.ph{width:200px;height:150px;background:linear-gradient(135deg,#3b2a20,#1a1210)}"""

ws = Path(tempfile.mkdtemp())
(ws / "index.html").write_text(BAD_HTML, encoding="utf-8")
(ws / "style.css").write_text(BAD_CSS, encoding="utf-8")
rep = verifier.verify(ws, "landing page", viewports=(1440,), design=True, image_needs=NEEDS, tier="normal")
assert not rep.error, rep.error
fails = {r.check: r.detail for r in rep.failures()}
print("\n".join(f"FAIL {k}: {v[:140]}" for k, v in fails.items()))
expect = {
    "design: no default link colours or underlined nav links": "rgb(0, 0, 238)",
    "design: logo on one line": "height",
    "design: primary CTA is a styled button": "text-decoration underline",
    "design: text contrast vs actual pixels (incl. over images)": "2.",          # white on amber ~2.7:1
    "design: declared fonts actually loaded": "Playfair Display",
    "design: paragraph measure 30-80ch": "ch",
    "design: spacing on the scale (no bands, no outsized gaps)": "band between header",
    "design: images real, sized, consistent": "4 image needs but only 0 <img> and 3 gradient",
    "design: hero is not a flat colour block": "no image",
}
for check, frag in expect.items():
    assert check in fails, f"not flagged: {check}"
    assert frag in fails[check], (check, fails[check])
assert "heading-to-content gap" in fails["design: spacing on the scale (no bands, no outsized gaps)"]
assert not rep.passed

# Simple tier: the same defects are WARNINGS, not blockers
rep_s = verifier.verify(ws, "landing page", viewports=(1440,), design=True, image_needs=NEEDS, tier="simple")
assert any(r.check.startswith("design:") for r in rep_s.warnings()) and \
    not any(r.check.startswith("design:") for r in rep_s.failures())

# ── the corrected page: real images, loaded font, styled logo/CTA, overlay hero, measured text ──────────────────
good = Path(tempfile.mkdtemp())
(good / "images").mkdir()
Image.new("RGB", (1600, 900), (120, 90, 60)).save(good / "images" / "hero-1600.jpg")
for i in (1, 2, 3):
    Image.new("RGB", (960, 720), (90 + i * 20, 60, 40)).save(good / "images" / f"card-{i}-960.jpg")
font_src = next((p for p in (Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / n
                             for n in ("georgia.ttf", "arial.ttf", "segoeui.ttf")) if p.is_file()), None)
assert font_src, "a system TTF is needed to prove font loading offline"
shutil.copy(font_src, good / "display.ttf")
cards = "".join(f'<article class="card"><img src="images/card-{i}-960.jpg" width="960" height="720" alt="Drink {i}" '
                f'loading="lazy" decoding="async"><h3>Drink {i}</h3><p>Bright and sweet with a long finish.</p></article>'
                for i in (1, 2, 3))
(good / "index.html").write_text(f"""<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Kiln</title>
<link rel="stylesheet" href="style.css"></head><body>
<header><div class="container bar"><a class="logo" href="#top">Kiln Coffee</a>
<nav><a href="#menu">Menu</a><a href="#about">About</a></nav></div></header>
<main>
<section class="hero"><img src="images/hero-1600.jpg" width="1600" height="900" alt="Espresso pouring" decoding="async">
<div class="container hero-copy"><h1>Small-batch coffee</h1><p>Roasted every Tuesday on Ember Lane.</p>
<a class="btn-primary" href="#menu">See the menu</a></div></section>
<section id="menu"><div class="container"><h2>Menu</h2><div class="cards">{cards}</div></div></section>
<section id="about"><div class="container"><h2>About</h2><p>{LONG}</p></div></section>
</main><footer><div class="container"><p>12 Ember Lane</p></div></footer></body></html>""", encoding="utf-8")
(good / "style.css").write_text(""":root{--bg:#1a1210;--surface:#2a1d15;--text:#f3e6d8;--accent:#d98c3f;--on-accent:#1a1210}
@font-face{font-family:'Kiln Display';src:url(display.ttf) format('truetype');font-display:swap}
body{margin:0;font-family:system-ui,sans-serif;background:var(--bg);color:var(--text);line-height:1.6}
h1,h2,.logo{font-family:'Kiln Display',Georgia,serif}
a{color:inherit;text-decoration:none}
.container{max-width:1200px;margin:0 auto;padding:0 24px}
header{position:sticky;top:0;z-index:5;background:var(--surface);border-bottom:1px solid #3b2a20}
.bar{display:flex;justify-content:space-between;align-items:center;min-height:64px}
.logo{white-space:nowrap;font-weight:700;color:var(--accent);font-size:22px}
nav{display:flex;gap:24px} nav a{display:inline-flex;align-items:center;min-height:44px;padding:0 4px}
.hero{position:relative;min-height:72vh;display:grid;align-items:end;overflow:hidden}
.hero img{position:absolute;inset:0;width:100%;height:100%;object-fit:cover}
.hero::before{content:'';position:absolute;inset:0;background:rgba(26,18,16,.72);z-index:1}
.hero-copy{position:relative;z-index:2;padding-bottom:64px}
.btn-primary{display:inline-flex;align-items:center;min-height:44px;padding:14px 28px;border-radius:999px;
  background:var(--accent);color:var(--on-accent);font-weight:600}
section:not(.hero){padding:96px 0} h2{margin:0 0 24px} p{max-width:68ch}
.cards{display:grid;grid-template-columns:repeat(3,1fr);gap:24px}
.card img{width:100%;height:auto;aspect-ratio:4/3;object-fit:cover;border-radius:12px}
.card h3{margin:16px 0 8px} footer{padding:48px 0;background:var(--surface)}""", encoding="utf-8")
rep2 = verifier.verify(good, "landing page", viewports=(1440, 375), design=True, image_needs=NEEDS, tier="normal")
design_fails = [f"{r.viewport} {r.check}: {r.detail}" for r in rep2.failures() if r.check.startswith("design:")]
assert not design_fails, "\n".join(design_fails)
print("design lint tests passed: the Kiln defects are flagged, the corrected page is clean")
