# -*- coding: utf-8 -*-
"""Design intelligence for the agent, backed by the ui-ux-pro-max skill.

The skill ships its own searchable catalogue (styles, product palettes, font
pairings, UX guidelines, motion presets) and a CLI that turns a product
description into a concrete design system: exact hex tokens, a font pairing
with its Google Fonts URL, a motion spec and a pre-delivery checklist.

Rather than duplicating 3.7 MB of that data, this module shells out to the
skill's own search script and hands the result to the models. If the skill is
not installed the agent still runs -- it just falls back to the generic
quality bar in the Web Design playbook.
"""

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from config import UIUX_SKILL_DIR

SEARCH_TIMEOUT = 90          # the catalogue is local; this is generous
MAX_QUERY_CHARS = 220        # the CLI ranks on keywords, not whole paragraphs

# Cache per (query, project) so building the prompt on every step of a run
# does not re-spawn the subprocess.
_cache = {}


def _script() -> Path:
    return Path(UIUX_SKILL_DIR).expanduser() / "scripts" / "search.py"


def is_installed() -> bool:
    return _script().is_file()


def is_enabled() -> bool:
    try:
        import settings
        return bool(settings.get().design.get("use_skill", True))
    except Exception:
        return True


def is_available() -> bool:
    """Installed (bundled with the app) AND switched on in Settings > Design (on by default)."""
    return is_installed() and is_enabled()


def _python() -> str:
    """The interpreter running the agent, so the subprocess matches it."""
    return sys.executable or shutil.which("python") or "python"


def _run(args: list, timeout: int = SEARCH_TIMEOUT) -> str:
    script = _script()
    if not script.is_file():
        return ""
    try:
        r = subprocess.run([_python(), str(script)] + args,
                           capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace",
                           cwd=str(script.parent))
    except (subprocess.TimeoutExpired, OSError):
        return ""
    if r.returncode != 0:
        return ""
    return (r.stdout or "").strip()


#: Filler that dilutes keyword ranking. Implementation words ("html", "css",
#: "javascript") go too: they describe the stack, not the design direction.
_STOPWORDS = {
    "build", "builds", "building", "create", "created", "make", "making", "add",
    "using", "use", "used", "with", "and", "the", "for", "into", "from", "that",
    "this", "then", "than", "them", "they", "their", "there", "these", "those",
    "please", "also", "should", "must", "need", "needs", "want", "wants", "like",
    "not", "never", "only", "each", "every", "all", "any", "some", "more", "most",
    "html", "css", "javascript", "vanilla", "plain", "file", "files", "code",
    "separate", "three", "index", "style", "script", "function", "functions",
    "working", "real", "same", "before", "based", "keep", "kept", "via", "such",
    "own", "out", "over", "under", "when", "while", "where", "which", "without",
}


def _clean_query(goal: str, context_hints: str = "") -> str:
    """Keyword soup beats a paragraph: the CLI ranks on meaningful terms."""
    text = f"{goal} {context_hints}".lower()
    # Hex codes, punctuation and URLs add nothing to keyword ranking.
    text = re.sub(r"#[0-9a-f]{3,8}\b", " ", text)
    text = re.sub(r"https?://\S+", " ", text)
    text = re.sub(r"[^a-z0-9\s-]", " ", text)
    words, seen = [], set()
    for w in text.split():
        if len(w) < 3 or w in seen or w in _STOPWORDS:
            continue
        seen.add(w)
        words.append(w)
    query = " ".join(words)[:MAX_QUERY_CHARS]
    # The catalogue ranks on keywords, so a request that says "premium" still
    # matches youth/startup styles unless the intent is spelled out. These
    # terms pull ranking toward the restrained, editorial end of the catalogue.
    # "website landing page" keeps it on web rather than native app chrome.
    return f"{query} {_intent_terms(text)} website landing page".strip()


#: Intent -> extra ranking terms. Without this, "premium grocery" scored a
#: bright blue/purple block style; with it the catalogue returns the stone +
#: gold, serif-headline direction the word "premium" actually implies.
_INTENT_TERMS = (
    (("premium", "luxury", "luxurious", "elegant", "elegance", "boutique",
      "refined", "high-end", "upscale", "sophisticated", "classy", "exclusive"),
     "luxury refined editorial minimal restrained whitespace serif sophisticated"),
    (("dashboard", "admin", "analytics", "metrics", "console", "reporting"),
     "dashboard data density table"),
    (("playful", "fun", "kids", "children", "game", "gaming", "quirky"),
     "playful energetic friendly"),
    (("corporate", "enterprise", "finance", "bank", "legal", "insurance",
      "medical", "clinic", "health"),
     "trust authority professional credible"),
    (("portfolio", "agency", "studio", "creative", "photography"),
     "editorial showcase visual"),
)


def _intent_terms(text: str) -> str:
    terms = [extra for triggers, extra in _INTENT_TERMS
             if any(t in text for t in triggers)]
    # Nothing matched: a neutral request still deserves a considered look
    # rather than whatever the raw nouns happen to rank against.
    return " ".join(terms) if terms else "modern clean professional"


def project_name(goal: str) -> str:
    """A short label for the design system header."""
    words = re.findall(r"[A-Za-z0-9']+", goal or "")
    skip = {"build", "create", "make", "a", "an", "the", "me", "please", "using"}
    kept = [w for w in words if w.lower() not in skip][:4]
    return " ".join(kept) or "Website"


def design_system(goal: str, context_hints: str = "", name: str = "",
                  variance: int = 4, motion: int = 3, density: int = 3) -> str:
    """A complete design system for this build, as markdown.

    variance/motion/density are the skill's own dials. The defaults lean
    premium-restrained: balanced layout, subtle motion, spacious spacing.
    """
    query = _clean_query(goal, context_hints)
    name = name or project_name(goal)
    key = (query, name, variance, motion, density)
    if key in _cache:
        return _cache[key]

    out = _run([query, "--design-system", "-p", name,
                "--format", "markdown", "--full",
                "--variance", str(variance),
                "--motion", str(motion),
                "--density", str(density)])
    # A design system without colours is not usable guidance; treat it as absent.
    if out and "### Colors" not in out:
        out = ""
    _cache[key] = out
    return out


def search(query: str, domain: str = "ux", max_results: int = 3) -> str:
    """Targeted lookup in one catalogue domain (ux, style, color, typography...)."""
    return _run([query, "--domain", domain, "-n", str(max_results), "--full"])


def format_for_prompt(system: str) -> str:
    """Wrap the design system with its precedence rules.

    The catalogue fills in taste the request left unspecified -- it does not
    get to overrule a user who named their own colours or fonts. Stating the
    order here stops a request for "ivory and evergreen" being rebuilt in the
    catalogue's stone and gold.
    """
    if not system:
        return ""
    return (
        "=== DESIGN SYSTEM FOR THIS BUILD ===\n"
        "Generated for this request by the ui-ux-pro-max design catalogue.\n\n"
        "PRECEDENCE:\n"
        "1. Colours, fonts or styling the USER named explicitly always win.\n"
        "2. For anything the user did not specify, use the values below exactly.\n"
        "3. Never mix half of one palette with half of another.\n\n"
        "HOW TO APPLY:\n"
        "- Declare every colour as a CSS custom property on :root using the\n"
        "  variable names given, then reference var(--...) everywhere. No raw\n"
        "  hex values scattered through the rules.\n"
        "- Load the font pairing from the Google Fonts URL given, and give every\n"
        "  family a real fallback stack.\n"
        "- Follow the section order in the Pattern unless the user asked for\n"
        "  different sections.\n"
        "- Implement the Motion spec with CSS transitions plus an\n"
        "  IntersectionObserver. Do NOT add GSAP or any other library for it.\n"
        "- Every box in the Pre-Delivery Checklist must be true before you\n"
        "  call complete.\n\n"
        f"{system}\n"
        "=== END DESIGN SYSTEM ===\n\n"
    )
