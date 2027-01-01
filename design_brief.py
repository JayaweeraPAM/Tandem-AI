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

CONTENT_SPEC = """"content": {
  "site_name": "<a real, specific name>", "tagline": "<one line>", "nav": ["<labels>"],
  "blocks": [{"id": "<about|features|...>", "heading": "<real heading>", "text": "<1-3 real sentences>"}],
  "items": [ {<one object per thing the page lists, with EVERY field the goal names>} ]
}
YOU write the content; the Coder only lays it out. It must be real, specific and publishable for THIS goal (a reader
should not be able to tell it was generated): concrete names, numbers, dates, details. Never lorem ipsum, never
"Article 1". When the page lists things (blog posts, products, projects, team, testimonials, FAQs) give 6-9 items;
when an item opens a detail view, its full body is 3-5 real paragraphs as HTML (<p>, <h3>, <ul>, <blockquote>).
Every item has a "category"; "nav"/filter labels are exactly those categories (plus "All"). Plain ASCII hyphens.
Keep the whole "content" under ~14,000 characters."""

PLANNER_BLOCK = """
DESIGN BRIEF + CONTENT + IMAGES (visual build): add three more keys to the JSON object.
"design_brief": {
  "fonts": {"display": "<the DESIGN SYSTEM's heading font, unless the user named one>", "body": "<its body font>"},
  "palette": {"bg": "#......", "surface": "#......", "text": "#......", "muted": "#......", "accent": "#......",
              "on_accent": "#......", "border": "#......"},
  (palette: take these from the DESIGN SYSTEM above - Background, Card, Foreground, Muted Foreground, Accent,
   On Accent, Border - unless the user named colours. The engine derives the matching light/dark theme itself.)
  "hero": "photo-overlay | split",
  "radius": "12px", "section_padding": {"desktop": "96px", "mobile": "64px"},
  "cta": "solid accent button, on_accent text, padding 14px 28px, radius 999px",
  "card": "4:3 photo, 24px padding, 12px radius, 1px border, hover lift",
  "motion": "subtle | none"
},
"image_needs": [ {"id": "hero", "purpose": "hero|card|about|gallery|background", "query": "<2-4 words, subject first,
  e.g. 'espresso pour'>", "orientation": "landscape|portrait|square", "min_width": 1600,
  "mood": "<warm, low-key>", "text_overlay": true, "alt_hint": "<what the photo shows>",
  "for": "<the content item id or ui_brief section id this photo belongs to>"} ]
""" + "{CONTENT_SPEC}" + """
IMAGES ARE PER CONTENT: give one image need for the hero, one for each section that shows a photo, and one for EACH
content item that shows a picture (a card, product, dish, destination, team member), with "for" set to that item's
"id". Build each query from THAT item's own name so the photo shows that exact thing: 2-4 words, the subject
first (e.g. "flat white coffee", "iced matcha latte", "Fushimi Inari gates"), never a generic topic word alone
("coffee", "travel"). No camera, lighting or mood words in the query ("top view", "close-up", "warm light",
"cozy"): free photo libraries match every word, so long queries find nothing. Mood goes in "mood". Items of one
kind (seasonal bouquets, menu variants, team members) each get a query that names what makes THAT one different
("tulip bouquet", "sunflower bouquet", "dried flower bouquet", "winter berry wreath"), never the same words with a
season or number added. Up to 16 needs. Never write image URLs or file names: the engine searches licensed photo libraries with
your queries and gives the coder the exact path or link for each item. Markup steps must use real <img> elements
for every image need, not gradient placeholders.
"""

PLANNER_BLOCK = PLANNER_BLOCK.replace("{CONTENT_SPEC}", CONTENT_SPEC)


def content_prompt(goal: str, files, design_system: str = "") -> str:
    """A short, single-purpose Planner call for the site's content (used when the plan came back without it:
    an optional key at the end of a long planning prompt is easy for a model to skip)."""
    ds = from_design_system(design_system)
    look = (f"Look: {ds['fonts']['display']} + {ds['fonts']['body']}, accent {ds['palette']['accent']}.\n"
            if ds.get("fonts") and ds.get("palette") else "")
    return ("You are the content writer for a website build. Write ONLY the content; the code is written by "
            "someone else.\n\nGOAL:\n" + goal.strip()[:3000] + "\n\nFILES BEING BUILT: " + ", ".join(files) + "\n"
            + look + "\nReply with ONLY a JSON object with one key:\n{" + CONTENT_SPEC + "}\n")


# last resort only (no design system and no Planner brief): neutral, not tied to any one kind of site
DEFAULT_BRIEF = {"fonts": {"display": "Plus Jakarta Sans", "body": "Inter"},
                 "palette": {"bg": "#FAFAFA", "surface": "#FFFFFF", "text": "#0F172A", "muted": "#475569",
                             "accent": "#4F46E5", "on_accent": "#FFFFFF", "border": "#E2E8F0"},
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


# UI/UX Pro Max design system -> brief. It prints colours as "#FAFAFA (--color-background)" (terminal box) or
# "| `#FAFAFA` | `--color-background` |" (markdown); fonts as "Heading: Outfit" / "**Heading:** Outfit".
DS_COLOR = re.compile(r"#([0-9A-Fa-f]{6})\b[^\n#]{0,40}?--color-([a-z-]+)")
DS_FONT = re.compile(r"(Heading|Body)\W{0,6}\s*([A-Z][A-Za-z0-9 ]{1,38}?)\s*(?:\(|\||\n|$|\*|,)", re.M)
DS_MAP = {"bg": "background", "surface": "card", "text": "foreground", "muted": "muted-foreground",
          "accent": "accent", "on_accent": "on-accent", "border": "border"}


def from_design_system(text: str) -> dict:
    """The palette + fonts UI/UX Pro Max chose for this build, as a partial brief ({} when none)."""
    if not text:
        return {}
    cols = {}
    for m in DS_COLOR.finditer(text):
        cols.setdefault(m.group(2).lower(), "#" + m.group(1).upper())
    pal = {k: cols[v] for k, v in DS_MAP.items() if v in cols}
    if "accent" not in pal and "primary" in cols:
        pal["accent"], pal["on_accent"] = cols["primary"], cols.get("on-primary", "#FFFFFF")
    if "surface" not in pal and "bg" in pal:
        pal["surface"] = pal["bg"]
    fonts = {}
    for m in DS_FONT.finditer(text):
        key = "display" if m.group(1) == "Heading" else "body"
        name = m.group(2).strip()
        if key not in fonts and FONT.match(name) and name.lower() not in ("font", "fonts", "google"):
            fonts[key] = name
    out = {}
    if len(pal) >= 4:
        out["palette"] = pal
    if fonts:
        out["fonts"] = fonts
    return out


def _lum(hexc: str) -> float:
    r, g, b = (c / 255 for c in images.hex_rgb(hexc))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _mix(a: str, b: str, t: float) -> str:
    x, y = images.hex_rgb(a), images.hex_rgb(b)
    return "#%02x%02x%02x" % tuple(round(p + (q - p) * t) for p, q in zip(x, y))


def alt_palette(pal: dict) -> tuple:
    """The opposite theme of `pal` (light <-> dark), keeping its accent and hue: (mode_of_pal, alt_mode, alt)."""
    light = _lum(pal["bg"]) > 0.5
    if light:      # derive dark from the light palette's own ink, so it stays the same family
        bg = _mix(_mix(pal["text"], "#0b0d12", 0.6), pal["accent"], 0.05)   # rich, faintly tinted, not pure black
        alt = {"bg": bg, "surface": _mix(bg, "#ffffff", 0.06), "text": _mix(pal["bg"], "#ffffff", 0.3),
               "muted": _mix(pal["muted"], "#ffffff", 0.45), "accent": pal["accent"], "on_accent": pal["on_accent"],
               "border": _mix(bg, "#ffffff", 0.14)}
    else:
        bg = _mix(pal["text"], "#ffffff", 0.7)
        alt = {"bg": bg, "surface": _mix(bg, "#ffffff", 0.6), "text": _mix(pal["bg"], "#000000", 0.35),
               "muted": _mix(pal["muted"], "#000000", 0.55), "accent": pal["accent"], "on_accent": pal["on_accent"],
               "border": _mix(bg, "#000000", 0.12)}
    return ("light" if light else "dark"), ("dark" if light else "light"), alt


def _fix_contrast(pal: dict, notes: list, label: str = "") -> list:
    table = []
    for fg, bg in PAIRS:
        c = images.contrast(images.hex_rgb(pal[fg]), images.hex_rgb(pal[bg]))
        if c < 4.5:
            new = _fix(pal[fg], pal[bg], 4.5)
            notes.append(f"{label}contrast {fg} {pal[fg]} on {bg} {pal[bg]} was {c:.2f}:1; {fg} changed to {new}")
            pal[fg] = new
            c = images.contrast(images.hex_rgb(new), images.hex_rgb(pal[bg]))
        table.append((fg, bg, round(c, 2)))
    return table


# ── what the request itself says about the look ─────────────────────────────────────────────────────────
_KNOWN_FONTS = ("Inter Tight", "Inter", "Plus Jakarta Sans", "DM Sans", "DM Serif Display", "Manrope", "Poppins", "Montserrat", "Roboto",
                "Open Sans", "Lato", "Nunito Sans", "Nunito", "Work Sans", "Space Grotesk", "Outfit", "Sora", "Urbanist", "Figtree",
                "Geist", "IBM Plex Sans", "Source Sans 3", "Raleway", "Rubik", "Karla", "Lexend", "Public Sans", "Archivo", "Syne",
                "Bricolage Grotesque", "Instrument Serif", "Instrument Sans", "Playfair Display", "Cormorant Garamond", "Lora",
                "Merriweather", "Libre Baskerville", "Fraunces", "Bodoni Moda", "Cinzel", "Oswald", "Bebas Neue", "Jost",
                "Barlow", "Quicksand", "Mulish", "Albert Sans", "Hanken Grotesk", "Onest")
_SHOWY = {"Bodoni Moda", "Cinzel", "Playfair Display", "Cormorant Garamond", "Cormorant", "Great Vibes", "Italiana", "Bebas Neue",
          "Abril Fatface", "Gloock", "DM Serif Display", "Libre Bodoni"}
_BRAND = (("blue", "#2563EB"), ("indigo", "#4F46E5"), ("green", "#15803D"), ("emerald", "#047857"), ("teal", "#0F766E"),
          ("violet", "#7C3AED"), ("purple", "#7C3AED"))
_DARK = r"(?:dark|charcoal|black|near-black|navy|slate|midnight)"
_DARK_SIDEBAR = re.compile(r"\b" + _DARK + r"(?:[- ](?:gr[ae]y|blue|charcoal|slate|navy|coloured|colored|themed?))* (?:left |main |fixed |"
                           r"persistent )?(?:side ?bar|navigation rail)\b|\bside ?bar(?: is| in|:| with a| background)*:? " + _DARK + r"\b", re.I)


def named_fonts(text: str) -> list:
    """Fonts the request names, in its order; only on lines about type ("Inter" is also half of "interface")."""
    out = []
    for line in (text or "").splitlines():
        if not re.search(r"(?i)\bfonts?\b|typograph|typeface|headings?\b", line):
            continue
        hits = []
        for f in _KNOWN_FONTS:
            m = re.search(r"(?<![\w-])" + re.escape(f) + r"(?![\w-])", line)
            if m and not any(a <= m.start() < b for a, b, _ in hits):
                hits.append((m.start(), m.end(), f))
        out += [f for _, _, f in sorted(hits)]
    return list(dict.fromkeys(out))


def honour(brief: dict, text: str, software: bool = False) -> list:
    """What the user wrote about the look wins over the Planner, in code: an inventory app that asked for Inter and a
    charcoal sidebar got Bodoni, brown buttons and a white sidebar. Returns notes; the brief is changed in place."""
    notes, fonts, pal = [], named_fonts(text), brief["palette"]
    if fonts:
        new = {"display": fonts[0], "body": fonts[1] if len(fonts) > 1 else fonts[0]}
        if set(brief["fonts"].values()) - set(fonts):
            notes.append(f"fonts from the request: {new['display']} + {new['body']} (the Planner had "
                         f"{brief['fonts']['display']} + {brief['fonts']['body']})")
            brief["fonts"] = {**brief["fonts"], **new}
    elif software and brief["fonts"]["display"] in _SHOWY:
        notes.append(f"{brief['fonts']['display']} is a poster typeface; an app gets {DEFAULT_BRIEF['fonts']['display']}")
        brief["fonts"] = dict(DEFAULT_BRIEF["fonts"])
    old = pal["accent"]
    m = re.search(r"(?i)\b(?:accent|primary|brand)\b[^\n#]{0,40}(#[0-9a-f]{6})\b", text or "")
    if m:
        pal["accent"] = m.group(1).upper()
    elif software and not re.search(r"(?i)\b(?:gold(?:en)?|brown|bronze|copper|amber|luxury|earthy?)\b", text or ""):
        r, g, b = images.hex_rgb(old)
        if r > g > b and r - b > 60 and not re.search(r"(?i)\borange\b", text or "") or (r > g > b and r - b > 60 and r < 190):
            look = "\n".join(x for x in (text or "").splitlines() if not re.search(r"(?i)status|indicator|badge|alert", x))
            named = [(x.start(), h) for c, h in _BRAND for x in [re.search(r"(?i)\b" + c + r"\b", look)] if x]
            pal["accent"] = min(named)[1] if named else DEFAULT_BRIEF["palette"]["accent"]
    if pal["accent"].upper() != old.upper():
        pal["on_accent"] = "#FFFFFF"
        notes.append(f"accent {pal['accent']} instead of {old}")
        brief["contrast"] = _fix_contrast(pal, notes)
        brief["mode"], brief["alt_mode"], alt = alt_palette(pal)
        for under in ("bg", "surface"):
            if images.contrast(images.hex_rgb(alt["accent"]), images.hex_rgb(alt[under])) < 4.5:
                alt["accent"] = _fix(alt["accent"], alt[under], 4.5)
        _fix_contrast(alt, notes, f"{brief['alt_mode']} theme: ")
        brief["palette_alt"] = alt
    m = _DARK_SIDEBAR.search(text or "")
    if m:
        brief["sidebar"] = "#131C31" if re.search(r"(?i)navy|midnight|blue", m.group(0)) else "#1D2126"
        notes.append("dark sidebar, as the request asks")
    return notes


def sidebar_css(brief: dict) -> str:
    """The app kit's sidebar in the dark colour the user asked for, in both themes."""
    bg = (brief or {}).get("sidebar")
    if not bg:
        return ""
    accent = _fix(brief["palette"]["accent"], bg, 4.5)
    return ("\n/* the dark sidebar the request asks for */\n"
            f".sidebar {{ --surface: {bg}; --text: #F5F6F8; --muted: #B3B9C4; --border: rgba(255, 255, 255, .12); --accent: {accent};\n"
            "  --hover: rgba(255, 255, 255, .07); --accent-soft: rgba(255, 255, 255, .12); color: var(--text); }\n"
            f".sidebar .logo-mark, .sidebar .btn-primary {{ --accent: {brief['palette']['accent']}; }}\n")


MAX_NEEDS = 16


def validate(brief, needs, design_system: str = "", content: dict = None) -> tuple:
    """Returns (brief, needs, notes). Never raises. What the Planner left out comes from the UI/UX Pro Max design
    system chosen for THIS build; only without one does it fall back to the playbook defaults (logged)."""
    notes = []
    ds = from_design_system(design_system)
    base = {**DEFAULT_BRIEF, **ds,
            "palette": {**DEFAULT_BRIEF["palette"], **ds.get("palette", {})},
            "fonts": {**DEFAULT_BRIEF["fonts"], **ds.get("fonts", {})}}
    b = dict(base)
    if isinstance(brief, dict):
        b.update({k: v for k, v in brief.items() if v})
    elif ds:
        notes.append("the Planner gave no design_brief; using the UI/UX Pro Max design system ("
                     + ", ".join(f"{k} {v}" for k, v in base["palette"].items() if k in ("bg", "accent"))
                     + f", {base['fonts']['display']} + {base['fonts']['body']})")
    else:
        notes.append("the Planner gave no design_brief; playbook defaults used")
    pal = dict(base["palette"])
    pal.update({k: v for k, v in (b.get("palette") or {}).items() if isinstance(v, str) and HEX.match(v)})
    fonts = dict(base["fonts"])
    fonts.update({k: v.strip() for k, v in (b.get("fonts") or {}).items() if isinstance(v, str) and FONT.match(v.strip())})
    table = _fix_contrast(pal, notes)
    # both themes, always: a light/dark toggle then switches between two complete, contrast-checked palettes
    mode, alt_mode, alt = alt_palette(pal)
    # the accent is also used for small text (ratings, labels, links): champagne gold reads on black, not on white
    for under in ("bg", "surface"):
        if images.contrast(images.hex_rgb(alt["accent"]), images.hex_rgb(alt[under])) < 4.5:
            alt["accent"] = _fix(alt["accent"], alt[under], 4.5)
    _fix_contrast(alt, notes, f"{alt_mode} theme: ")
    b["palette"], b["fonts"], b["contrast"] = pal, fonts, table
    b["mode"], b["alt_mode"], b["palette_alt"] = mode, alt_mode, alt
    out = []
    items = (content or {}).get("items") if isinstance(content, dict) else None
    item_ids = {str(it["id"]): it["id"] for it in (items if isinstance(items, list) else [])
                if isinstance(it, dict) and it.get("id") is not None}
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
        target = str(n.get("for") or n.get("item_id") or "").strip().lstrip("#")
        if target:
            out[-1]["for"] = target[:60]
            if target in item_ids:
                out[-1]["item_id"] = item_ids[target]
    if needs and not out:
        notes.append("image_needs were present but unusable")
    return b, out[:MAX_NEEDS], notes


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


def theme_css(brief: dict) -> str:
    """Both themes from one brief: html[data-theme] (set by the page's toggle) wins, else the OS preference."""
    alt = brief.get("palette_alt")
    if not alt:
        return ""
    mode, alt_mode = brief.get("mode", "light"), brief.get("alt_mode", "dark")
    var = lambda p: "\n".join(f"  --{k.replace('_', '-')}: {v};" for k, v in p.items())  # noqa: E731
    return (f":root {{ color-scheme: {mode}; }}\n"
            f':root[data-theme="{mode}"] {{\n  color-scheme: {mode};\n{var(brief["palette"])}\n}}\n'
            f':root[data-theme="{alt_mode}"] {{\n  color-scheme: {alt_mode};\n{var(alt)}\n}}\n'
            f"@media (prefers-color-scheme: {alt_mode}) {{\n  :root:not([data-theme]) {{\n    color-scheme: {alt_mode};\n"
            + "\n".join("  " + ln for ln in var(alt).split("\n")) + "\n  }\n}\n"
            # text over a photo: the photo and its --overlay-* do not change with the theme, so neither do the colours
            f".on-photo {{\n  color-scheme: {mode};\n{var(brief['palette'])}\n  color: var(--text);\n}}")


THEME_JS = ("THEME (light/dark): the engine defines BOTH palettes. The toggle only sets the attribute on <html>: "
            "document.documentElement.dataset.theme = 'light' | 'dark'; save it in localStorage and re-apply it on "
            "load before first paint (an inline script in <head> is fine). NEVER define theme colours yourself, "
            "never use body.dark / .light-mode classes for colours: every colour is var(--bg), var(--surface), "
            "var(--text), var(--muted), var(--accent), var(--on-accent), var(--border).")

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
- hero, when the page has one: generous height (min 56vh), the display font large, a short supporting line, one primary CTA;
  with a hero photo: the <img> fills it (object-fit cover) under a ::before gradient using var(--overlay-hero) so text stays readable.
- text over a photo (hero, image cards, a backdrop): put class "on-photo" on that element. It keeps the colours that match the photo in
  BOTH themes; without it the light/dark toggle turns the text unreadable.
- surfaces: cards and panels use var(--surface) with a soft layered shadow (0 1px 2px + 0 12px 32px, low alpha), never a flat
  block of colour; the page background is var(--bg).
- modal / overlay (if any): a fixed backdrop rgba(0,0,0,.55) with backdrop-filter blur(6px); the panel max-width var(--measure)+4rem,
  var(--surface), radius var(--radius), opens with opacity + translateY(12px) -> 0 over 250ms; Esc and the backdrop close it.
- footer: brand line + links on desktop, stacked under 768px; muted text."""


def content_block(content: dict, rel: str) -> str:
    """The Planner's real copy for one file. Data lists go verbatim into JS; site copy into HTML."""
    if not isinstance(content, dict) or not content:
        return ""
    import json as _json
    ext = rel.rsplit(".", 1)[-1].lower()
    items = content.get("items") if isinstance(content.get("items"), list) else []
    copy = {k: v for k, v in content.items() if k != "items"}
    parts = []
    if ext in ("html", "htm") and copy:
        parts.append("CONTENT - use this exact copy (site name, tagline, navigation, section text); never invent "
                     "placeholder text:\n" + _json.dumps(copy, ensure_ascii=False, indent=1)[:4000])
    if ext in ("js", "mjs", "jsx", "ts", "tsx") and items:
        parts.append(f"DATA - the page's {len(items)} items, written by the Planner. Put ALL of them in your data "
                     "array exactly as given (same fields, full text, every item); do not shorten or drop any. The "
                     "data does not count toward the line limit:\n"
                     + _json.dumps(items, ensure_ascii=False, indent=1)[:16000])
        if any(isinstance(i, dict) and i.get("image") for i in items):
            parts.append("Each item's \"image\" is a real photo of THAT item (a local path or a licensed link): "
                         "render it as <img src={item.image} alt={item.image_alt} loading=\"lazy\"> in the item's "
                         "card, never another item's photo and never a different URL.")
    if ext in ("html", "htm") and items and not any(rel.endswith(e) for e in (".js",)):
        parts.append(f"The {len(items)} items are rendered by the script from its data array; the HTML only needs "
                     "their empty container.")
    return "\n\n".join(parts)


def coder_block(brief: dict, image_result: dict, rel: str, content: dict = None, needs: list = None) -> str:
    """Values for one file. HTML gets the font link, image markup and copy; CSS the tokens and components; JS the
    theme contract and the data."""
    if not brief:
        return ""
    ext = rel.rsplit(".", 1)[-1].lower()
    parts = []
    if ext in ("html", "htm"):
        parts.append("PUT THIS IN <head> (fonts must load):\n" + font_link(brief))
        mb = images.markup_block(image_result or {}, needs)
        if mb:
            parts.append(mb)
        parts.append('The primary CTA is <a class="btn-primary" href="#...">; the logo is <a class="logo" href="#top">.')
    if ext == "css":
        parts.append("DO NOT write a :root block or any theme colours ([data-theme], .dark, .light-mode, "
                     "prefers-color-scheme): the engine inserts both light and dark tokens itself. Use ONLY these "
                     "tokens with var(): " + token_names(brief, image_result))
        parts.append(COMPONENT_VALUES)
    if ext in ("html", "htm", "js", "mjs", "jsx", "ts", "tsx") and brief.get("palette_alt"):
        parts.append(THEME_JS)
    cb = content_block(content or {}, rel)
    if cb:
        parts.append(cb)
    return "\n\n".join(parts)


ROOT_RX = re.compile(r":root\s*\{[^{}]*\}\s*", re.S)
# variable-only theme blocks: ":root[data-theme=dark] {--bg:..}", "[data-theme='dark'] {..}", "body.dark {--x:..}"
THEME_BLOCK_RX = re.compile(r"(?:html|:root|body)?(?:\[data-theme[^\]]*\]|\.(?:dark|light)(?:-mode|-theme)?)\s*"
                            r"\{(?:\s*--[\w-]+\s*:[^;{}]*;)+\s*\}\s*", re.S)
# @charset / @import up to the ';' that ENDS the rule: a Google Fonts URL has ';' inside it
# (css2?family=Work+Sans:wght@400;600;700), so quoted strings and url(...) are taken as a whole
HEAD_RX = re.compile(r"""@(?:charset|import)\s+(?:url\(\s*(?:"[^"]*"|'[^']*'|[^)]*)\s*\)|"[^"]*"|'[^']*')[^;{}]*;[ \t]*\n?""",
                     re.I)


def apply_tokens(css: str, brief: dict, image_result: dict = None) -> str:
    """The ENGINE owns the tokens: drop every :root block the model wrote and insert the DesignSpec one at the top
    (after @charset / @import, which must stay first). Values can never drift between rewrites."""
    body = re.sub(r"/\* design tokens: written by the engine.*?/\* end design tokens \*/\s*", "", css, flags=re.S)
    body = ROOT_RX.sub("", body)
    body = THEME_BLOCK_RX.sub("", body)                    # theme colour blocks the model wrote anyway
    body = re.sub(r"/\* design tokens: written by the engine[^*]*\*/\s*", "", body)
    head = [m.group(0).strip() for m in HEAD_RX.finditer(body)]
    head.sort(key=lambda h: not h.lower().startswith("@charset"))          # @charset must come first
    body = HEAD_RX.sub("", body)
    themes = theme_css(brief)
    out = ("\n".join(head) + ("\n" if head else "") + "/* design tokens: written by the engine from the design "
           "brief - do not edit */\n" + root_css(brief, image_result) + "\n" + (themes + "\n" if themes else "")
           + "/* end design tokens */\n\n" + body.lstrip())
    import write_guard                                  # never turn a complete file into a "cut off" one
    if write_guard.truncation_problem("style.css", out) and not write_guard.truncation_problem("style.css", css):
        return css
    return out


def token_names(brief: dict, image_result: dict = None) -> str:
    return ", ".join(re.findall(r"(--[\w-]+):", root_css(brief, image_result)))


def needs_summary(needs: List[dict]) -> str:
    return ", ".join(f"{n['id']} ({n['purpose']}: {n['query']})" for n in needs)
