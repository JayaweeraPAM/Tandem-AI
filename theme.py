# -*- coding: utf-8 -*-
"""Design tokens for the agent UI.

A restrained, Apple-flavoured dark palette: near-black ground, one elevated
surface for cards, hairline borders instead of heavy outlines, and a single
saturated accent per element type. Greys are tinted very slightly blue so the
UI reads as deliberate rather than washed out.
"""

import tkinter.font as tkfont

# ── Surfaces ──────────────────────────────────────────────────────────────
BG_APP    = "#0C0D11"   # window ground (deep charcoal)
BG_SIDE   = "#0F1014"   # sidebar and header
BG_ELEV   = "#14161B"   # card
BG_ELEV_2 = "#1B1D24"   # inset panel inside a card (code, output)
BG_HOVER  = "#242730"
BORDER    = "#262932"   # hairline
BORDER_HI = "#363A46"
BORDER_ERR = "#4A2C30"  # failed card edge: readable, not an alarm

# ── Text ──────────────────────────────────────────────────────────────────
TEXT      = "#F5F5F7"   # primary
TEXT_SEC  = "#B0B0BA"   # secondary / labels
TEXT_TERT = "#8A8A96"   # timestamps, hints

# ── Accents (Apple system colours) ────────────────────────────────────────
BLUE   = "#0A84FF"
GREEN  = "#30D158"
ORANGE = "#FF9F0A"
RED    = "#FF453A"
PURPLE = "#BF5AF2"
TEAL   = "#40C8E0"
YELLOW = "#FFD60A"
PINK   = "#FF375F"

# ── Agents: one colour each, used everywhere that agent appears ───────────
PLANNER  = "#4C8DFF"    # blue
CODER    = "#A78BFA"    # purple
REVIEWER = "#34D399"    # green
AGENT_COLOR = {"planner": PLANNER, "coder": CODER, "reviewer": REVIEWER}
AGENT_LABEL = {"planner": "Planner", "coder": "Coder", "reviewer": "Reviewer"}

# Per-tool accent + glyph, so a step's type is readable at a glance.
TOOL_STYLE = {
    "write_file":     (BLUE,   "◆", "Write"),
    "read_file":      (PURPLE, "◈", "Read"),
    "run_command":    (ORANGE, "▸", "Command"),
    "browser_action": (TEAL,   "◉", "Browser"),
    "complete":       (GREEN,  "✓", "Complete"),
    "step_done":      (GREEN,  "✓", "Step done"),
    "add_component":  (CODER,  "◆", "Component"),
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
    ROLE_BRAINSTORMING: (PLANNER,  "PLANNER"),
    ROLE_CODING:        (CODER,    "CODER"),
    "planner":          (PLANNER,  "PLANNER"),
    "coder":            (CODER,    "CODER"),
    "reviewer":         (REVIEWER, "REVIEWER"),
    "approval":         (GREEN,    "PLAN APPROVAL"),
}

# ── Geometry ──────────────────────────────────────────────────────────────
R_PANEL = 12     # floating glass panels
GUTTER  = 8      # 8px grid: the gap between panels, where the wallpaper shows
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
