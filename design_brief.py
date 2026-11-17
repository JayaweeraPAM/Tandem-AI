"""DesignBrief + image needs: concrete design decisions made BEFORE any file is written.

The Planner (and Reviewer) read the playbook and return a `design_brief` and `image_needs` with the plan. Code then
validates them, COMPUTES contrast for every text/background pair and repairs failing colours, and turns the brief
into exact values. The Coder never sees the playbook or adjectives: it gets a :root block, a font <link>, component
values and the image markup, nothing to improvise."""
from __future__ import annotations

import re
import urllib.parse
from typing import List

import images

PLANNER_BLOCK = """
DESIGN BRIEF + IMAGES (visual build): add two more keys to the JSON object.
"design_brief": {
  "fonts": {"display": "<Google font family, e.g. Fraunces>", "body": "<e.g. Inter>"},
  "palette": {"bg": "#1a1210", "surface": "#2a1d15", "text": "#f3e6d8", "muted": "#c9b8a6", "accent": "#d98c3f",
              "on_accent": "#1a1210", "border": "#3b2a20"},
  "hero": "photo-overlay | split",
  "radius": "12px", "section_padding": {"desktop": "96px", "mobile": "64px"},
  "cta": "solid accent button, on_accent text, padding 14px 28px, radius 999px",
  "card": "4:3 photo, 24px padding, 12px radius, 1px border, hover lift",
  "motion": "subtle | none"
},
"image_needs": [ {"id": "hero", "purpose": "hero|card|about|gallery|background", "query": "<specific photo search,
  e.g. 'espresso pour close-up dark moody'>", "orientation": "landscape|portrait|square", "min_width": 1600,
  "mood": "<warm, low-key>", "text_overlay": true, "alt_hint": "<what the photo shows>"} ]
Give 3-8 image_needs with SPECIFIC queries (never just "coffee"). Never write image URLs or file names: the engine
fetches licensed photos and gives the coder exact local paths. Markup steps must use real <img> elements for every
image need, not gradient placeholders.
"""

DEFAULT_BRIEF = {"fonts": {"display": "Fraunces", "body": "Inter"},
                 "palette": {"bg": "#1a1210", "surface": "#2a1d15", "text": "#f3e6d8", "muted": "#c9b8a6",
                             "accent": "#d98c3f", "on_accent": "#1a1210", "border": "#3b2a20"},
                 "hero": "photo-overlay", "radius": "12px",
                 "section_padding": {"desktop": "96px", "mobile": "64px"},
                 "cta": "solid accent button, on_accent text, padding 14px 28px, radius 999px",
                 "card": "4:3 photo, 24px padding, 12px radius, 1px border, hover lift", "motion": "subtle"}
PAIRS = (("text", "bg"), ("muted", "bg"), ("text", "surface"), ("muted", "surface"), ("on_accent", "accent"))
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
FONT = re.compile(r"^[A-Za-z0-9 ]{2,40}$")


def _fix(fg: str, bg: str, need: float) -> str:
    """Move fg toward white or black (whichever contrasts more with bg) until the pair passes."""
    f, b = images.hex_rgb(fg), images.hex_rgb(bg)
    best = None
    for target in ((255, 255, 255), (0, 0, 0)):          # try both directions; keep the smallest change that passes
        for i in range(21):
            t = i / 20
            c = tuple(round(x + (y - x) * t) for x, y in zip(f, target))
            if images.contrast(c, b) >= need:
                if best is None or t < best[0]:
                    best = (t, c)
                break
    if best is None:                                      # neither reaches it: the more contrasting extreme
        w, k = (255, 255, 255), (0, 0, 0)
        return "#ffffff" if images.contrast(w, b) >= images.contrast(k, b) else "#000000"
    return "#%02x%02x%02x" % best[1]


def validate(brief, needs) -> tuple:
    """Returns (brief, needs, notes). Never raises: missing parts fall back to the playbook defaults (logged)."""
    notes = []
    b = dict(DEFAULT_BRIEF)
    if isinstance(brief, dict):
        b.update({k: v for k, v in brief.items() if v})
    else:
        notes.append("the Planner gave no design_brief; playbook defaults used")
    pal = dict(DEFAULT_BRIEF["palette"])
    pal.update({k: v for k, v in (b.get("palette") or {}).items() if isinstance(v, str) and HEX.match(v)})
    fonts = dict(DEFAULT_BRIEF["fonts"])
    fonts.update({k: v.strip() for k, v in (b.get("fonts") or {}).items() if isinstance(v, str) and FONT.match(v.strip())})
    table = []
    for fg, bg in PAIRS:
        need = 4.5
        c = images.contrast(images.hex_rgb(pal[fg]), images.hex_rgb(pal[bg]))
        if c < need:
            new = _fix(pal[fg], pal[bg], need)
            notes.append(f"contrast {fg} {pal[fg]} on {bg} {pal[bg]} was {c:.2f}:1; {fg} changed to {new}")
            pal[fg] = new
            c = images.contrast(images.hex_rgb(new), images.hex_rgb(pal[bg]))
        table.append((fg, bg, round(c, 2)))
    b["palette"], b["fonts"], b["contrast"] = pal, fonts, table
    out = []
    for i, n in enumerate(needs if isinstance(needs, list) else []):
        if not isinstance(n, dict) or not str(n.get("query") or "").strip():
            continue
        purpose = str(n.get("purpose") or "card").lower()
        out.append({"id": re.sub(r"[^a-z0-9-]+", "-", str(n.get("id") or f"img-{i + 1}").lower()).strip("-"),
                    "purpose": purpose if purpose in images.PURPOSES else "card",
                    "query": str(n["query"]).strip()[:100],
                    "orientation": n.get("orientation") if n.get("orientation") in ("landscape", "portrait", "square")
                    else "landscape",
                    "min_width": int(n.get("min_width") or (1600 if purpose == "hero" else 960)),
                    "mood": str(n.get("mood") or ""), "text_overlay": bool(n.get("text_overlay")),
                    "alt_hint": str(n.get("alt_hint") or "")[:140]})
    if needs and not out:
        notes.append("image_needs were present but unusable")
    return b, out[:8], notes


def font_link(brief: dict) -> str:
    fams = list(dict.fromkeys([brief["fonts"]["display"], brief["fonts"]["body"]]))
    q = "&".join("family=" + urllib.parse.quote_plus(f) + ":wght@400;600;700" for f in fams)
    return ('<link rel="preconnect" href="https://fonts.googleapis.com">'
            '<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
            f'<link href="https://fonts.googleapis.com/css2?{q}&display=swap" rel="stylesheet">')


def root_css(brief: dict, image_result: dict = None) -> str:
    p, f = brief["palette"], brief["fonts"]
    sp = brief.get("section_padding") or {}
    lines = [":root {"]
    lines += [f"  --{k.replace('_', '-')}: {v};" for k, v in p.items()]
    lines += [f"  --font-display: '{f['display']}', Georgia, serif;",
              f"  --font-body: '{f['body']}', system-ui, -apple-system, 'Segoe UI', sans-serif;",
              "  --fs-14: 0.875rem; --fs-16: 1rem; --fs-20: 1.25rem; --fs-25: 1.5625rem; --fs-31: 1.9375rem;",
              "  --fs-39: 2.4375rem; --fs-49: 3.0625rem; --fs-61: 3.8125rem;",
              "  --space-1: 8px; --space-2: 16px; --space-3: 24px; --space-4: 32px; --space-6: 48px;",
              "  --space-8: 64px; --space-12: 96px;",
              f"  --radius: {brief.get('radius') or '12px'}; --radius-pill: 999px;",
              f"  --section-pad: {sp.get('desktop') or '96px'}; --section-pad-mobile: {sp.get('mobile') or '64px'};",
              "  --measure: 68ch; --container: 1200px;"]
    for r in ((image_result or {}).get("images") or {}).values():
        if r.overlay:
            lines.append(f"  --overlay-{r.id}: {r.overlay};")
    lines.append("}")
    return "\n".join(lines)


COMPONENT_VALUES = """COMPONENT VALUES (exact):
- body: font-family var(--font-body); font-size var(--fs-16); line-height 1.6; color var(--text); background var(--bg).
- h1, h2, .logo: font-family var(--font-display); h1 font-size clamp(var(--fs-39), 6vw, var(--fs-61)); line-height 1.1.
- a: color inherit; text-decoration none. .logo: white-space nowrap; font-weight 700; color var(--accent).
- nav links: font-size var(--fs-16); gap var(--space-3); hover color var(--accent); :focus-visible outline 2px solid var(--accent), offset 2px.
- .btn-primary (the CTA is a button-styled <a>): display inline-flex; align-items center; min-height 44px; padding 14px 28px;
  border-radius var(--radius-pill); background var(--accent); color var(--on-accent); font-weight 600; no underline.
- header: position sticky; top 0; background var(--surface); border-bottom 1px solid var(--border). No gap between header and hero.
- sections: padding var(--section-pad) 0 (var(--section-pad-mobile) under 768px); heading-to-content gap var(--space-3).
- paragraphs: max-width var(--measure).
- .container: max-width var(--container); margin 0 auto; padding 0 var(--space-3) (var(--space-2) under 768px).
- cards: grid gap var(--space-3); image aspect-ratio 4/3, object-fit cover, width 100%; padding var(--space-3); border-radius var(--radius);
  border 1px solid var(--border); hover transform translateY(-4px) over 200ms.
- hero (photo-overlay): position relative; min-height 72vh; display grid; align-items end; <img> absolutely fills it with object-fit cover;
  a ::before or .hero-overlay layer with background linear-gradient(to right, var(--overlay-hero), transparent);
  text left-aligned inside .container, above the overlay (z-index 1).
- footer: 3 columns on desktop (brand blurb, links, contact/hours), stacked under 768px; muted text; image credit line."""


def coder_block(brief: dict, image_result: dict, rel: str) -> str:
    """Values for one file. HTML gets the font link, image markup and credits; CSS gets :root and components."""
    if not brief:
        return ""
    ext = rel.rsplit(".", 1)[-1].lower()
    parts = []
    if ext in ("html", "htm"):
        parts.append("PUT THIS IN <head> (fonts must load):\n" + font_link(brief))
        mb = images.markup_block(image_result or {})
        if mb:
            parts.append(mb)
        parts.append('The primary CTA is <a class="btn-primary" href="#...">; the logo is <a class="logo" href="#top">.')
    if ext == "css":
        parts.append("DO NOT write a :root block: the engine inserts the design tokens itself. Use ONLY these "
                     "tokens with var(): " + token_names(brief, image_result))
        parts.append(COMPONENT_VALUES)
    return "\n\n".join(parts)


ROOT_RX = re.compile(r":root\s*\{[^{}]*\}\s*", re.S)
# @charset / @import up to the ';' that ENDS the rule: a Google Fonts URL has ';' inside it
# (css2?family=Work+Sans:wght@400;600;700), so quoted strings and url(...) are taken as a whole
HEAD_RX = re.compile(r"""@(?:charset|import)\s+(?:url\(\s*(?:"[^"]*"|'[^']*'|[^)]*)\s*\)|"[^"]*"|'[^']*')[^;{}]*;[ \t]*\n?""",
                     re.I)


def apply_tokens(css: str, brief: dict, image_result: dict = None) -> str:
    """The ENGINE owns the tokens: drop every :root block the model wrote and insert the DesignSpec one at the top
    (after @charset / @import, which must stay first). Values can never drift between rewrites."""
    body = ROOT_RX.sub("", css)
    body = re.sub(r"/\* design tokens: written by the engine[^*]*\*/\s*", "", body)
    head = [m.group(0).strip() for m in HEAD_RX.finditer(body)]
    head.sort(key=lambda h: not h.lower().startswith("@charset"))          # @charset must come first
    body = HEAD_RX.sub("", body)
    out = ("\n".join(head) + ("\n" if head else "") + "/* design tokens: written by the engine from the design "
           "brief - do not edit */\n" + root_css(brief, image_result) + "\n\n" + body.lstrip())
    import write_guard                                  # never turn a complete file into a "cut off" one
    if write_guard.truncation_problem("style.css", out) and not write_guard.truncation_problem("style.css", css):
        return css
    return out


def token_names(brief: dict, image_result: dict = None) -> str:
    return ", ".join(re.findall(r"(--[\w-]+):", root_css(brief, image_result)))


def needs_summary(needs: List[dict]) -> str:
    return ", ".join(f"{n['id']} ({n['purpose']}: {n['query']})" for n in needs)
