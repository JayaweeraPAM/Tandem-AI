"""How a software product should look: its own screens instead of stock photos, one calm brand colour.

A task manager build searched free photo libraries for "task manager" and "project board": it got a screenshot of
Chrome's Task Manager, a plough patent and a 1980s press photo. For software the honest picture is the product."""
from __future__ import annotations

import re
from typing import List, Optional

_SOFTWARE = re.compile(r"(?i)\b(?:task|project|time|habit|expense|budget|inventory|order|ticket|password|file|content|event|"
                       r"student|employee|customer) (?:manager|management|tracker|tracking|planner)\b|\b(?:to-?do|kanban|crm|erp|saas|"
                       r"dashboard|admin panel|help ?desk|issue tracker|bug tracker|invoic\w+|note[- ]taking|notes app|chat app|"
                       r"analytics|web ?app|software|productivity|url shortener|calculator|tracker)\b")
# these sell or show real things: photos belong there even when the request also says "dashboard" or "app"
_REAL_THINGS = re.compile(r"(?i)\b(?:shop|store|e-?commerce|caf[eé]|coffee|restaurant|bakery|food|recipe|menu|travel|hotel|tour|"
                          r"trip|real estate|property|properties|rental|portfolio|photograph\w*|photos?|images?|pictures?|gallery|blog|"
                          r"magazine|news|fashion|clothing|gym|fitness|salon|florist|flowers?|wedding|museum|movies?|music|cars?|"
                          r"pets?|products?|marketplace|clinic|dental)\b")
# "an inventory management system" is software although it is full of the word "products"
_SYSTEM = re.compile(r"(?i)\b(?:management|tracking|billing|admin(?:istration)?|point[- ]of[- ]sale) (?:(?:web|saas) ?)*"
                     r"(?:system|software|platform|app(?:lication)?|tool|dashboard)\b|\bsaas (?:[\w-]+ )?(?:dashboard|platform|app(?:lication)?|"
                     r"product|interface|tool)\b|\badmin (?:panel|dashboard)\b")
_STOREFRONT = re.compile(r"(?i)\be-?commerce\b|\bstorefront\b|\bonline (?:shop|store)\b|\bmarketplace\b|\bshopping\b|\bstock photos?\b|"
                         r"\b(?:photo|image) gallery\b|\breal photos?\b")
_COLOUR = re.compile(r"(?i)#[0-9a-f]{3,6}\b|\b(?:red|orange|amber|yellow|gold|green|teal|blue|navy|indigo|purple|violet|pink|magenta|"
                     r"brown|beige|cream|black|white|gr[ae]y|monochrome|pastel|neon|colou?r(?:s|ful)?|palette)\b")

PLANNER_RULES = (
    "SOFTWARE PRODUCT (these rules override the photo and testimonial rules above):\n"
    "- No stock photos anywhere: \"image_needs\" is []. The hero shows a PRODUCT PREVIEW: a component drawn in HTML/CSS that "
    "looks like the app's own main screen with 3-5 realistic sample rows. Each feature card shows a small drawn piece of the "
    "interface (a list, a calendar, progress bars), a different one per card.\n"
    "- Show and describe only what this app really does. No invented customers, quotes, logos, user counts or ratings: instead "
    "of testimonials plan \"How it works\", use cases or an FAQ.\n"
    "- Palette: one brand colour for buttons and active states on quiet neutrals. Red, amber and green are for status only. "
    "Never fill a whole section with a bright accent.\n\n")

CODER_RULES = (
    "## Pictures (this is software: no photos)\n"
    "- There are no photo files and none are needed. Do not add <img> photos, stock image links or empty image boxes.\n"
    "- Hero: build a `ProductPreview` component in HTML/CSS that looks like this app's own main screen: window frame, title, "
    "progress or key numbers, and 3-5 realistic rows with status badges. Use the same tokens as the real screens so it follows "
    "light and dark mode. Give the wrapper role=\"img\" and one aria-label, and set aria-hidden on what is inside.\n"
    "- Feature cards: a small drawn piece of the interface in each (list, calendar, progress bars...), different per card, only "
    "for features the app has.\n"
    "- People are initials in a circle, never a photo.\n"
    "- Where the wireframe or steps say photo, use these drawn previews instead.\n"
    "- The accent colour is for buttons, links and active states. A call-to-action band uses a deep, calm shade, not the bright "
    "accent across the whole width.\n")


def is_software(goal: str, goal_type: str = "") -> bool:
    text = goal or ""
    if _SYSTEM.search(text) and not _STOREFRONT.search(text):
        return True
    return bool(_SOFTWARE.search(text)) and not _REAL_THINGS.search(text)


def names_colours(text: str) -> bool:
    return bool(_COLOUR.search(text or ""))


def without_people(needs: Optional[List[dict]], content: Optional[dict]) -> List[dict]:
    """No stock photo for a named person: a search for "engineering lead portrait" returns fishing leads and
    strangers, and a stranger's face under an invented name is wrong even when it is a portrait."""
    items = (content or {}).get("items") if isinstance(content, dict) else None
    people = {str(it.get("id")) for it in (items if isinstance(items, list) else []) if isinstance(it, dict)
              and any(it.get(k) for k in ("quote", "testimonial", "role", "job_title"))}
    return [n for n in needs or [] if str(n.get("item_id") or n.get("for") or n.get("id")) not in people]


def refine(brief: dict, design_system: str, user_text: str) -> List[str]:
    """Software: the design system's PRIMARY is the brand colour; its accent is a small highlight that turned whole
    pages pink. Colours the user named are kept. Returns notes; the brief is changed in place."""
    import design_brief as db
    import images
    pal, notes = brief["palette"], []
    rgb = images.hex_rgb
    if not names_colours(user_text):
        cols = {}
        for m in db.DS_COLOR.finditer(design_system or ""):
            cols.setdefault(m.group(2).lower(), "#" + m.group(1).upper())
        primary = cols.get("primary")
        if primary and pal["accent"].upper() == cols.get("accent") and primary != pal["accent"].upper():
            notes.append(f"accent {pal['accent']} replaced by the design system's main colour {primary}")
            pal["accent"], pal["on_accent"] = primary, cols.get("on-primary", "#FFFFFF")
        if db._lum(pal["bg"]) > 0.5 and pal["bg"].upper() == pal["surface"].upper():
            pal["bg"] = db._mix(pal["bg"], pal["accent"], 0.035)
            notes.append("page background tinted so white cards stand out")
    brief["contrast"] = db._fix_contrast(pal, notes)
    brief["mode"], brief["alt_mode"], alt = db.alt_palette(pal)
    dark = alt if brief["alt_mode"] == "dark" else pal
    for i in range(1, 15):                               # links and active states are accent-coloured text on dark
        if images.contrast(rgb(dark["accent"]), rgb(dark["surface"])) >= 4.5:
            break
        dark["accent"] = db._mix(dark["accent"], "#ffffff", 0.08)
    if images.contrast(rgb(dark["on_accent"]), rgb(dark["accent"])) < 4.5:
        dark["on_accent"] = db._mix(dark["bg"], "#000000", 0.3)
    db._fix_contrast(alt, notes, f"{brief['alt_mode']} theme: ")
    brief["palette_alt"] = alt
    brief["hero"] = "split: copy beside a drawn product preview"
    brief["card"] = "drawn interface detail, 24px padding, 12px radius, 1px border, hover lift"
    return notes
