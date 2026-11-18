"""Motion One for plain HTML/CSS/JS builds: the vanilla counterpart of reactbits.py.

Nothing is vendored and nothing is installed: the engine adds ONE <script> tag for the library
(CDN, ~5KB) and hands the Coder the exact API plus a short list of vetted patterns, so a static
three-file site gets real motion without a bundler, a package manager or a framework.

The engine owns the tag (ensure_tag), so the model can never half-wire the library: it writes the
calls, we guarantee the global exists and that the page loads it before its own scripts.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional

VERSION = "11"
CDN_SRC = f"https://cdn.jsdelivr.net/npm/motion@{VERSION}/dist/motion.min.js"
TAG = f'<script src="{CDN_SRC}"></script>'
GLOBAL = "Motion"                      # the UMD build exposes window.Motion

TAG_RX = re.compile(r"<script[^>]+src=[\"'][^\"']*\bmotion(?:@[\w.]+)?[^\"']*\.js[\"'][^>]*>\s*</script>", re.I)
USE_RX = re.compile(r"\bMotion\s*\.\s*(?:animate|scroll|inView|stagger|timeline|spring)\b|"
                    r"(?<![\w.])(?:animate|inView|stagger|scroll)\s*\(", re.I)

CODER_BLOCK = """MOTION (Motion One is already loaded by index.html - the engine adds the tag, never write one yourself):
- The library is the global `Motion`. Destructure once at the top of script.js:
    const { animate, inView, stagger } = Motion;
- Reveal a section when it scrolls in (use this instead of hand-rolling IntersectionObserver). This is the
  SHAPE, not the selectors: replace SECTION_SELECTOR and ITEM_SELECTOR with classes that really exist in
  index.html - copying these placeholders animates nothing.
    inView('SECTION_SELECTOR', (info) => {
      animate(info.target.querySelectorAll('ITEM_SELECTOR'),
              { opacity: [0, 1], transform: ['translateY(24px)', 'none'] },
              { delay: stagger(0.08), duration: 0.5, easing: 'ease-out' });
    }, { amount: 0.3 });
- A hover lift stays in CSS (:hover + transition). Use JS motion only for entrances, counters and
  sequences CSS cannot express.
- Animate ONLY opacity and transform. Never animate width/height/top/left/margin: they relayout the
  page every frame and the section jumps.
- Motion must be optional: wrap every call in
    if (!window.matchMedia('(prefers-reduced-motion: reduce)').matches) { ... }
  and make sure the page is fully readable with no animation at all (never start an element at
  opacity 0 in CSS unless the script is guaranteed to run)."""


def enabled(settings_obj=None) -> bool:
    try:
        S = settings_obj or __import__("settings").get()
        return bool(S.design.get("use_motion", True))
    except Exception:
        return True


def coder_block(rel: str = "") -> str:
    """The guidance for a Coder step. Only the script and the page need it."""
    if rel and Path(rel).suffix.lower() not in (".js", ".mjs", ".html", ".htm"):
        return ""
    return CODER_BLOCK


def uses_motion(js: str) -> bool:
    return bool(USE_RX.search(js or ""))


def has_tag(html: str) -> bool:
    return bool(TAG_RX.search(html or ""))


def ensure_tag(html: str) -> str:
    """Put the library tag in <head> (so it is defined before the page's own deferred scripts).

    A tag the model wrote itself is REPLACED by ours: it picks another version from memory (motion@10
    with a different build path), and then the API in the prompt is not the API on the page."""
    found = TAG_RX.search(html or "")
    if found:
        return html if CDN_SRC in found.group(0) else html[:found.start()] + TAG + html[found.end():]
    m = re.search(r"</head\s*>", html or "", re.I)
    if m:
        return html[:m.start()] + "  " + TAG + "\n" + html[m.start():]
    m = re.search(r"<body[^>]*>", html or "", re.I)
    if m:
        return html[:m.end()] + "\n" + TAG + html[m.end():]
    return html


def wire(ws, html_name: str = "index.html") -> List[str]:
    """Add the tag to the page when any of its scripts actually use the library. Returns notes."""
    ws = Path(ws)
    page = ws / html_name
    if not page.is_file() or (ws / "package.json").is_file():
        return []
    html = page.read_text(encoding="utf-8", errors="replace")
    pinned = has_tag(html) and CDN_SRC in html
    if pinned:
        return []
    if not has_tag(html) and not any(uses_motion(p.read_text(encoding="utf-8", errors="replace"))
                                     for p in sorted(ws.glob("*.js")) if p.is_file()):
        return []
    new = ensure_tag(html)
    if new == html:
        return []
    if has_tag(html):
        import write_guard
        write_guard.backup(ws, page)
        write_guard.atomic_write(page, new)
        return [f"{html_name} loaded another Motion One build: pinned it to {CDN_SRC.rsplit('/', 3)[-3]}"]
    import write_guard
    write_guard.backup(ws, page)
    write_guard.atomic_write(page, new)
    return [f"{html_name} uses Motion One but never loaded it: added the <script> tag"]


def missing_tag_finding(html: str, js_by_name: dict) -> Optional[str]:
    """'' / None when fine, else the message for the lint."""
    if not html or has_tag(html):
        return None
    users = [n for n, src in (js_by_name or {}).items() if uses_motion(src)]
    if not users:
        return None
    return (f"{', '.join(sorted(users))} calls Motion One (animate/inView/stagger) but index.html never "
            f"loads the library, so every call throws and nothing animates")
