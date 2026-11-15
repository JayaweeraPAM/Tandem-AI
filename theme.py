# -*- coding: utf-8 -*-
"""Design tokens for the agent UI.

A restrained, Apple-flavoured dark palette: near-black ground, one elevated
surface for cards, hairline borders instead of heavy outlines, and a single
saturated accent per element type. Greys are tinted very slightly blue so the
UI reads as deliberate rather than washed out.
"""

import tkinter.font as tkfont

# ── Surfaces ──────────────────────────────────────────────────────────────
BG_APP    = "#0B0B0F"   # window ground
BG_ELEV   = "#141418"   # card
BG_ELEV_2 = "#1B1B21"   # inset panel inside a card (code, output)
BG_HOVER  = "#22222A"
BORDER    = "#28282F"   # hairline
BORDER_HI = "#35353E"
BORDER_ERR = "#4A2C30"  # failed card edge: readable, not an alarm

# ── Text ──────────────────────────────────────────────────────────────────
TEXT      = "#F5F5F7"   # primary
TEXT_SEC  = "#9C9CA6"   # secondary / labels
TEXT_TERT = "#6B6B75"   # timestamps, hints

# ── Accents (Apple system colours) ────────────────────────────────────────
BLUE   = "#0A84FF"
GREEN  = "#30D158"
ORANGE = "#FF9F0A"
RED    = "#FF453A"
PURPLE = "#BF5AF2"
TEAL   = "#40C8E0"
YELLOW = "#FFD60A"
PINK   = "#FF375F"

# Per-tool accent + glyph, so a step's type is readable at a glance.
TOOL_STYLE = {
    "write_file":     (BLUE,   "◆", "Write"),
    "read_file":      (PURPLE, "◈", "Read"),
    "run_command":    (ORANGE, "▸", "Command"),
    "browser_action": (TEAL,   "◉", "Browser"),
    "complete":       (GREEN,  "✓", "Complete"),
    "plan":           (YELLOW, "◇", "Plan"),
    "goal":           (PINK,   "❯", "Goal"),
    "error":          (RED,    "×", "Error"),
    "note":           (TEXT_SEC, "•", "Note"),
    "analyze":        (YELLOW, "◇", "Analyze"),
    "approval":       (GREEN,  "✓", "Plan approval"),
}

# ── Model roles ───────────────────────────────────────────────────────────
# The two model roles the agent runs on. Only the functional names are ever
# shown; the selected model itself is an implementation detail.
ROLE_BRAINSTORMING = "brainstorming"
ROLE_CODING = "coding"

ROLE_STYLE = {
    ROLE_BRAINSTORMING: (YELLOW, "BRAINSTORMING"),
    ROLE_CODING:        (TEAL,   "CODING"),
    "approval":         (GREEN,  "PLAN APPROVAL"),
}

# ── Geometry ──────────────────────────────────────────────────────────────
R_CARD  = 16
R_INSET = 12
R_PILL  = 11
PAD     = 16
GAP     = 10

# ── Type ──────────────────────────────────────────────────────────────────
# CTkFont takes one family name, so resolve the best installed option once.
_UI_STACK   = ["SF Pro Display", "SF Pro Text", "Segoe UI Variable Display",
               "Segoe UI", "Helvetica Neue", "Arial"]
_MONO_STACK = ["SF Mono", "JetBrains Mono", "Cascadia Code", "Cascadia Mono",
               "Consolas", "Courier New"]

_resolved = {}


def _pick(stack, fallback):
    try:
        available = {f.lower() for f in tkfont.families()}
    except Exception:
        return fallback
    for name in stack:
        if name.lower() in available:
            return name
    return fallback


def ui_family() -> str:
    """Resolve lazily: font families are only queryable once Tk exists."""
    if "ui" not in _resolved:
        _resolved["ui"] = _pick(_UI_STACK, "Segoe UI")
    return _resolved["ui"]


def mono_family() -> str:
    if "mono" not in _resolved:
        _resolved["mono"] = _pick(_MONO_STACK, "Consolas")
    return _resolved["mono"]
