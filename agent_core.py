import os
import re
import json
import threading
from typing import List
from memory import build_memory_context, append_session
from llm import call_role
from tools import execute_tool, parse_tool_call
import design_intel
import settings as _settings
from plan import Plan, PlanError, extract_json

# Keeps the prompt from growing without bound over a long session.
MAX_HISTORY_TURNS = 24
MAX_TURN_CHARS = 1200          # a turn holding a whole HTML file drowns the model
MAX_TREE_ENTRIES = 120

SKIP_DIRS = {"node_modules", "__pycache__", ".git", "venv", ".venv", "dist-ssr", ".next"}


# ══════════════════════════════════════════════════════════════════════════════
#  WORKSPACE VIEW
# ══════════════════════════════════════════════════════════════════════════════

def workspace_tree(root: str, max_entries: int = MAX_TREE_ENTRIES) -> str:
    """A recursive listing so the agent can see what it has actually built."""
    lines = []
    try:
        for cur, dirs, files in os.walk(root):
            dirs[:] = [d for d in sorted(dirs) if d not in SKIP_DIRS and not d.startswith(".")]
            rel = os.path.relpath(cur, root)
            depth = 0 if rel == "." else len(rel.split(os.sep))
            indent = "  " * depth
            if rel != ".":
                lines.append(f"{indent}{os.path.basename(cur)}/")
            for f in sorted(files):
                try:
                    size = os.path.getsize(os.path.join(cur, f))
                except OSError:
                    size = 0
                lines.append(f"{indent}  {f} ({size} bytes)")
            if len(lines) > max_entries:
                lines.append("  ... (listing truncated)")
                break
    except Exception:
        return "  (unreadable)"
    return "\n".join(lines) if lines else "  (empty)"


# ══════════════════════════════════════════════════════════════════════════════
#  GOAL-TYPE PLAYBOOKS
# ══════════════════════════════════════════════════════════════════════════════

WEB_DESIGN_RULES = """=== WEB DESIGN / FRONTEND BUILD PLAYBOOK (follow this order) ===

STEP 0 - CHOOSE THE STACK, then commit to it:
  A) STATIC SITE - plain HTML + CSS + vanilla JS. Choose this only when the request
     has no component/state requirements. No npm, no build.
  B) REAL REACT APP (Vite) - choose this whenever the request mentions components,
     props, state, reusable UI, a cart, filters, or an "app". This needs npm.
  NEVER load React + Babel from a CDN and never ship raw .jsx to the browser:
  the browser cannot compile JSX, so the page renders blank. If you write .jsx
  files you MUST use option B with a real build.

FOR OPTION B, do exactly this, in this order:

1. write_file package.json  (exact shape, adjust the name only):
{
  "name": "site",
  "private": true,
  "version": "0.0.0",
  "type": "module",
  "scripts": { "build": "vite build" },
  "dependencies": { "react": "^18.3.1", "react-dom": "^18.3.1" },
  "devDependencies": { "@vitejs/plugin-react": "^4.3.1", "vite": "^5.4.0" }
}

2. write_file vite.config.js  - base MUST be './' so the built asset paths
   resolve from the dist/ subfolder:
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
export default defineConfig({ base: './', plugins: [react()] })

3. write_file index.html at the project ROOT (not in src/), containing
   <div id="root"></div> and <script type="module" src="/src/main.jsx"></script>.

4. write_file src/main.jsx - imports React, ReactDOM/client, App and the CSS,
   then createRoot(document.getElementById('root')).render(<App />).

5. write_file src/App.jsx plus one file per component under src/components/.
   Every import path must match a file you actually wrote, extension included.

6. run_command "npm install"   (this takes minutes - that is expected)

7. run_command "npm run build" - if it fails, READ the error, fix the file it
   names, and build again. Do not move on with a failing build.

8. browser_action navigate -> "dist/index.html" and read the report.

9. If the report shows JS exceptions, console errors, failed requests, or almost
   no visible text, the site is BROKEN. Fix the cause, rebuild, and re-open.
   Repeat until the report says VERIFIED.

NEVER run a dev server (npm run dev / vite / serve). It never exits and the run
will stall. You do not need one: browser_action already serves the workspace
over a local HTTP server, so modules, imports and fetch() all work normally.
Just build, then open the built file with browser_action.

FOR OPTION A: write index.html + style.css (+ script.js), then browser_action
navigate -> "index.html" and verify the same way.

VISUAL QUALITY BAR - every item is mandatory, not aspirational:

TOKENS
- Every colour, radius and shadow is a CSS custom property on :root. No raw hex
  values scattered through the rules.
- Use the DESIGN SYSTEM block's exact hex values and font pairing when one is
  supplied. Anything the user named explicitly outranks it.
- A type scale, not ad-hoc sizes: body 16px minimum, line-height 1.5+ on prose,
  headings on the display family, prices/labels on the mono family if given.

LAYOUT
- CSS Grid/Flexbox only. Never fixed px widths on containers; use max-width plus
  a fluid width, and a centred content column.
- Generous whitespace: section padding 4rem+ on desktop, 2rem+ on mobile.
- Verified responsive at 375px, 768px, 1024px and 1440px. No horizontal scroll
  at any width.

DEPTH
- Soft, layered shadows on cards - never 1px hard borders as the only
  separation. Rounded corners from a radius token.
- Hover states on everything clickable, 150-300ms transitions, cursor:pointer.

IMAGES - keyword photo services return the WRONG PICTURE far more often than
they return a broken one. A hero photo of the Eiffel Tower on a coffee site
destroys the premium feel even when the palette is perfect. So:

- BRAND-CRITICAL SURFACES (hero, section banners, empty states, decorative
  panels): do NOT use a random photo service. Build them from CSS gradients
  using the palette tokens, plus inline SVG shapes/patterns and real type. This
  always looks deliberate, always matches the brand, and can never 404 or
  return an off-topic image.
- PRODUCT / THUMBNAIL images, where a generic photo is acceptable: use
  https://loremflickr.com/<w>/<h>/<keyword>?lock=<n> with a distinct lock per
  image, or https://picsum.photos/seed/<keyword>/<w>/<h>. NEVER
  source.unsplash.com. Use concrete, common nouns as keywords.
- Any photo placed BEHIND text needs a gradient scrim over it, or the text
  fails contrast as soon as the photo changes.
- EVERY <img> gets width/height (or aspect-ratio) to reserve space, real alt
  text, loading="lazy" below the fold, and a two-stage onerror: first swap to
  the picsum URL, then to an inline SVG data-URI placeholder styled in the
  palette. Clear onerror before reassigning src or a failing image loops.
- loremflickr answers an unmatched keyword with a generic default image rather
  than an error, so onerror will not save you from a bad keyword.

ICONS
- Inline SVG only. Emoji are NOT icons - no emoji in buttons, nav or badges.

ACCESSIBILITY - non-negotiable:
- Text contrast 4.5:1 minimum against its actual background.
- Interactive controls are real <button>/<a> elements, never <div role="button">:
  div-buttons are not keyboard reachable. Anything clickable must be tabbable.
- A visible :focus-visible ring on every control. Never remove focus outlines.
- Touch targets 44x44px minimum with 8px+ spacing.
- Form inputs have real <label> elements (use .sr-only if visually hidden);
  errors appear next to the field, announced with aria-live.
- @media (prefers-reduced-motion: reduce) disables transforms and transitions.

MOTION
- Scroll reveal via IntersectionObserver plus a CSS transition. Do not add GSAP
  or any other animation library to a static site.
- Animate transform and opacity only - never width/height/top/left.

SELF-CHECK - do this WHILE WRITING each file, not by reading files back. You
already know what you wrote, and a read costs you a step you need for the build.
These are the defects that keep shipping:
- Every CSS class your JS creates must exist in the stylesheet, spelled
  identically. A mismatch here is the top cause of an unstyled page: decide the
  class names once, before you write the first file, and reuse that list.
- Every class the HTML references must be defined (.sr-only especially).
- Every interactive element needs a handler wired to an element that exists.
- Write COMPLETE files every time. Never emit "<!-- rest of code -->" or similar.

ORDER OF WORK - write the markup first so the class names are fixed, then the
stylesheet, then the script, then verify once in the browser:
  index.html -> style.css -> script.js -> browser_action navigate
Do not re-open a file you wrote unless the browser or a command reported an
error naming it. Budget your steps: one write per file, then verify.
"""

WRITE_CODE_RULES = """=== WRITING CODE ===
- Structured, modular, production-ready code following the language's style guide.
- Real error handling and logging, never silent failures.
- After writing, run the code (run_command) and fix what breaks before finishing.
"""

FIX_BUG_RULES = """=== FIXING BUGS ===
- read_file the relevant files first; find the true root cause before editing.
- Reproduce the bug with a command, apply a targeted fix, then re-run to prove it.
"""

REFACTOR_RULES = """=== REFACTORING ===
- Preserve external behaviour exactly; improve structure, naming, and modularity.
- Re-run the tests/commands after each change to prove nothing regressed.
"""

RESEARCH_RULES = """=== RESEARCH ===
- Gather evidence with read_file/run_command before drawing conclusions.
- Compare concrete options with trade-offs and report structured, cited findings.
"""

PLAYBOOKS = {
    "Web Design": WEB_DESIGN_RULES,
    "Write code": WRITE_CODE_RULES,
    "Fix bug": FIX_BUG_RULES,
    "Refactor": REFACTOR_RULES,
    "Research": RESEARCH_RULES,
}

TOOLS_BLOCK = """Available tools - reply with ONE raw JSON object and nothing else:
1. {"tool":"write_file","path":"src/App.jsx","content":"...complete file..."}
2. {"tool":"read_file","path":"src/App.jsx"}
3. {"tool":"run_command","command":"npm install"}
4. {"tool":"browser_action","action":"navigate","url_or_path":"dist/index.html"}
   {"tool":"browser_action","action":"click","selector":"#buy","url_or_path":"dist/index.html"}
5. {"tool":"complete","message":"what you built and how you verified it"}

Rules:
- No markdown, no code fences, no commentary - JSON only.
- One tool per response. Paths are relative to the working directory.
- Never call complete until the page has loaded clean in the browser.
"""


#: Repeated immediately before "Agent Choice:" so a long tool result can never
#: push the protocol out of the model's immediate attention. A prompt dominated
#: by echoed file content was the cause of the off-protocol and reasoning-only
#: replies that used to burn steps.
TOOL_REMINDER = """--- REPLY FORMAT (this overrides anything above) ---
Reply with ONE raw JSON object and NOTHING else. Start with { and end with }.
Do not narrate, do not think out loud, do not use code fences.
  {"tool":"write_file","path":"...","content":"...complete file..."}
  {"tool":"read_file","path":"..."}
  {"tool":"run_command","command":"..."}
  {"tool":"browser_action","action":"navigate","url_or_path":"..."}
  {"tool":"complete","message":"..."}
"""

#: A read costs a step, so re-reading a file the agent itself just wrote is the
#: single most common way these runs used to run out of budget.
NO_REREAD_RULE = ("You wrote these files yourself in this run, so their contents are "
                  "exactly what you wrote. Do NOT read_file any of them unless a "
                  "command or the browser reported an error naming that file:\n")


def requires_verification(goal_type: str) -> bool:
    return goal_type == "Web Design"


# ══════════════════════════════════════════════════════════════════════════════
#  PROMPT
# ══════════════════════════════════════════════════════════════════════════════

def build_system_prompt(ui_delegate, goal_type: str, goal: str = "",
                        plan: List[str] = None, context_hints: str = "",
                        step: int = 0, max_steps: int = 0) -> str:
    workspace = ui_delegate.current_workspace_path
    tree = workspace_tree(workspace)
    mem_ctx = build_memory_context(workspace)
    playbook = PLAYBOOKS.get(goal_type, "")

    plan_block = ""
    if plan:
        plan_block = "APPROVED PLAN (follow it, adapt only when something fails):\n" + \
                     "\n".join(f"  {line}" for line in plan) + "\n\n"

    # The brainstorming model's analysis, handed over once. It is static for the
    # whole run, so the coding model carries it without re-consulting the planner.
    brief_block = format_brief(getattr(ui_delegate, "plan_brief", None))

    # The design system is resolved once during brainstorming and reused, so
    # building the prompt each step never re-runs the catalogue lookup.
    design_block = design_intel.format_for_prompt(
        getattr(ui_delegate, "design_system", "") or "")

    written = getattr(ui_delegate, "written_files", None) or {}
    written_block = ""
    if written:
        written_block = NO_REREAD_RULE + "\n".join(
            f"  {path} ({size} chars)" for path, size in written.items()) + "\n\n"

    hints_block = f"USER CONTEXT HINTS: {context_hints}\n\n" if context_hints else ""

    progress = ""
    if max_steps:
        left = max_steps - step
        progress = f"Step {step + 1} of {max_steps} ({left} remaining).\n"
        if left <= 3:
            progress += ("Few steps left: finish the essential work, verify it in the "
                         "browser, then complete.\n")

    state = getattr(ui_delegate, "verify_state", {}) or {}
    if requires_verification(goal_type):
        if state.get("ok"):
            verify_block = "VERIFICATION STATUS: last browser check PASSED. You may complete.\n"
        elif state.get("errors"):
            verify_block = ("VERIFICATION STATUS: last browser check FAILED:\n"
                            + "\n".join(f"  - {e}" for e in state["errors"][:6])
                            + "\nFix these before completing.\n")
        else:
            verify_block = ("VERIFICATION STATUS: not verified yet. You must open the page "
                            "with browser_action and get a clean load before completing.\n")
    else:
        verify_block = ""

    return (
        "You are the CODING model of a two-model engineering agent, working on a "
        "real local machine. You have a shell, a filesystem, and a real browser.\n"
        "The plan below came from the brainstorming model and was approved by the "
        "user. Your job is implementation and verification, not re-planning.\n"
        "You work by taking ONE tool action at a time and reacting to its result.\n\n"
        f"GOAL ({goal_type}): {goal}\n\n"
        f"{hints_block}"
        f"{plan_block}"
        f"{brief_block}"
        f"{design_block}"
        f"{written_block}"
        f"{progress}"
        f"{verify_block}\n"
        f"{playbook}\n"
        f"Working directory: {workspace}\n"
        f"Files currently in the workspace:\n{tree}\n\n"
        f"{mem_ctx}\n\n"
        f"{TOOLS_BLOCK}"
    )


# ══════════════════════════════════════════════════════════════════════════════
#  BRAINSTORMING PHASE  (thinking + planning; runs on the brainstorming model)
# ══════════════════════════════════════════════════════════════════════════════

#: Sections the brainstorming model is asked for, beyond the plan itself.
BRIEF_SECTIONS = ("analysis", "files", "constraints", "acceptance")

_SECTION_HEADS = {
    "ANALYSIS": "analysis",
    "PLAN": "plan",
    "FILES": "files",
    "CONSTRAINTS": "constraints",
    "ACCEPTANCE CRITERIA": "acceptance",
    "ACCEPTANCE": "acceptance",
}


def format_brief(brief: dict) -> str:
    """Render the brainstorming brief for the coding model's prompt."""
    if not brief:
        return ""
    order = [("analysis", "ANALYSIS FROM THE BRAINSTORMING MODEL"),
             ("files", "FILES IDENTIFIED AS RELEVANT"),
             ("constraints", "CONSTRAINTS"),
             ("acceptance", "ACCEPTANCE CRITERIA")]
    out = []
    for key, heading in order:
        body = (brief.get(key) or "").strip()
        if body:
            out.append(f"{heading}:\n{body}")
    return "\n\n".join(out) + "\n\n" if out else ""


def brief_summary(brief: dict) -> str:
    """Short human-readable version for the AI Output timeline."""
    if not brief:
        return ""
    parts = []
    for key in BRIEF_SECTIONS:
        body = (brief.get(key) or "").strip()
        if body:
            parts.append(f"{key.upper()}\n{body}")
    return "\n\n".join(parts)


def _split_sections(text: str) -> dict:
    """Pull ANALYSIS / PLAN / FILES / CONSTRAINTS / ACCEPTANCE out of the reply."""
    buckets = {}
    current = None
    for raw in text.splitlines():
        stripped = raw.strip()
        head = stripped.rstrip(":").strip().upper()
        # A heading is the section name on a line of its own.
        if head in _SECTION_HEADS and len(stripped) <= len(head) + 2:
            current = _SECTION_HEADS[head]
            buckets.setdefault(current, [])
            continue
        if current:
            buckets[current].append(raw)
    return {k: "\n".join(v).strip() for k, v in buckets.items()}


#: Words that mean the result has a visible interface, so it needs a design
#: system even when the goal type is not literally "Web Design".
_VISUAL_WORDS = ("website", "web site", "webpage", "web page", "landing", "site",
                 "ui", "ux", "frontend", "front-end", "dashboard", "storefront",
                 "html", "css", "react", "page", "portfolio", "blog", "app")


def _is_visual(goal_type: str, goal: str) -> bool:
    if goal_type == "Web Design":
        return True
    low = (goal or "").lower()
    return any(w in low for w in _VISUAL_WORDS)


def _design_headline(design: str) -> str:
    """The style and font pairing, for a one-line log of what was chosen."""
    style = re.search(r"### Style\s*\n- \*\*Name:\*\*\s*(.+)", design)
    head = re.search(r"- \*\*Heading:\*\*\s*(.+)", design)
    body = re.search(r"- \*\*Body:\*\*\s*(.+)", design)
    bits = []
    if style:
        bits.append(style.group(1).strip())
    if head and body:
        bits.append(f"{head.group(1).strip()} / {body.group(1).strip()}")
    return " · ".join(bits) or "design system ready"


def _parse_steps(text: str, limit: int = 60) -> List[str]:
    steps = []
    for raw in text.splitlines():
        line = raw.strip().lstrip("-* ").strip()
        if not line:
            continue
        if line.startswith("```") or line.lower().startswith(("here", "plan:")):
            continue
        steps.append(line if line[0].isdigit() else f"{len(steps) + 1}. {line}")
        if len(steps) >= limit:
            break
    return steps


class PlannerFailed(Exception):
    """The Planner call failed or produced nothing usable. Never papered over with
    a default plan: the UI must show the failure and let the user decide."""

    def __init__(self, data: dict = None, reason: str = ""):
        super().__init__(reason or (data or {}).get("error", "planner failed"))
        self.data = data or {}
        self.reason = reason


STATIC_WEB_PLAN = [
    "1. Plan the page structure, then write index.html in full (semantic markup, "
    "linking styles.css and script.js).",
    "2. Write styles.css in full: layout, responsive breakpoints, typography, hover/focus states.",
    "3. Write script.js in full for any interaction. Plain browser JavaScript only - no "
    "frameworks, no build tools, no package manager.",
    "4. Open index.html in the browser and read the error report.",
    "5. Fix every console error, broken asset or blank/misaligned section, then re-verify.",
    "6. Complete once the page loads clean with real content.",
]

REACT_WEB_PLAN = [
    "1. Write package.json and vite.config.js with base './'.",
    "2. Write index.html with the #root mount point and module script.",
    "3. Write src/main.jsx, src/App.jsx and each component file in full.",
    "4. Run npm install.",
    "5. Run npm run build and fix any build errors.",
    "6. Open dist/index.html in the browser and read the error report.",
    "7. Fix every console error / blank render, rebuild, re-verify.",
    "8. Complete once the page loads clean with real content.",
]

UNDECIDED_WEB_PLAN = [
    "1. Decide the stack from the goal (static HTML/CSS/JS unless it needs a component app).",
    "2. Write the project files in full for that stack.",
    "3. Build if the stack needs it, fixing any build errors.",
    "4. Open the result in the browser and read the error report.",
    "5. Fix every console error / blank render, then re-verify.",
    "6. Complete once the page loads clean with real content.",
]

GENERIC_PLAN = [
    "1. Inspect the workspace and read the relevant files.",
    "2. Make the smallest change that moves the goal forward.",
    "3. Run it and read the output.",
    "4. Fix what broke and repeat until the goal is met.",
    "5. Complete with a summary of what was done and verified.",
]

# Explicit "no framework" wording always wins over a framework mention.
_STATIC_RX = re.compile(
    r"plain\s+(?:html|css|js|javascript)|vanilla|pure\s+(?:html|css)|"
    r"html\s*(?:,|/|&|\+|and)\s*css|static\s+(?:site|html|page|website)|"
    r"no[\s-]+(?:js\s+)?(?:frameworks?|libraries|react|vue|vite|npm|bundler|build\s*step)|"
    r"without\s+(?:any\s+)?(?:frameworks?|libraries|react|vue|vite|npm|a\s+build)",
    re.I)
_FRAMEWORK_RX = re.compile(r"\b(react|vite|next\.?js|vue|svelte|angular|npm|node\.?js|jsx)\b", re.I)


def detect_stack(goal: str, context_hints: str = "") -> str:
    """'static' | 'framework' | 'unspecified', from what the user actually said."""
    text = f"{goal or ''}\n{context_hints or ''}"
    if _STATIC_RX.search(text):
        return "static"
    if _FRAMEWORK_RX.search(text):
        return "framework"
    return "unspecified"


def fallback_plan(goal: str, goal_type: str, context_hints: str = "") -> "Plan":
    """The generic built-in plan as a Plan object, clearly flagged generic."""
    p = Plan.from_lines(_fallback_plan(goal, goal_type, context_hints), "low",
                        "Generic built-in plan: the Planner was unavailable, so this is not "
                        "tailored to your goal.", generic=True)
    return p


def _fallback_plan(goal: str, goal_type: str, context_hints: str = "") -> List[str]:
    """The generic built-in plan, chosen from the goal and hints. Never mentions
    Vite/React/npm unless the user asked for a framework or left the stack open
    on a non-web goal."""
    stack = detect_stack(goal, context_hints)
    if goal_type == "Web Design" or (stack != "unspecified" and _is_visual(goal_type, goal)):
        if stack == "static":
            return list(STATIC_WEB_PLAN)
        if stack == "framework":
            return list(REACT_WEB_PLAN)
        return list(UNDECIDED_WEB_PLAN)
    return list(GENERIC_PLAN)


PLAN_SCHEMA = """{
  "complexity": "low|medium|high",
  "reasoning": "<2-3 sentences: what the goal needs and why you sized the plan this way>",
  "steps": [
    {
      "id": "s1",
      "title": "<short imperative title>",
      "files": ["<files this step creates or edits>"],
      "instruction": "<what the coding model must do, concretely>",
      "acceptance_check": "<how to tell this step worked: a command, a page check, a file that must exist>",
      "depends_on": ["<ids of steps that must finish first; [] if none>"]
    }
  ]
}"""

PLANNING_RULES = (
    "Decide how many steps THIS goal needs. There is no fixed count.\n"
    "- Group trivial work into one step (for example several small files that belong together).\n"
    "- Split anything risky or large (a build, a big page, a refactor across many files) so each "
    "part can be checked on its own.\n"
    "- No padding: every step must change something or verify something.\n"
    "- Order steps so each can be verified; use depends_on only for real dependencies.\n"
    "- Include dependency install, build and browser verification only when they apply.\n"
)


def build_plan_prompt(ui_delegate, goal: str, goal_type: str, context_hints: str,
                      design_block: str = "") -> str:
    playbook = PLAYBOOKS.get(goal_type, "")
    hints = f"\nExtra context from the user: {context_hints}" if context_hints else ""
    size_hint = _settings.get().planning_hint()
    hint_line = (f"SIZE HINT for this plan (a hint for how big this kind of job usually is, "
                 f"NOT a limit): {size_hint}\n\n" if size_hint else "")
    return (
        "You are the PLANNER of a two-model engineering agent. You decide what has to "
        "happen and in what order; a separate CODING model carries each step out with "
        "write_file, read_file, run_command and a real browser. You do not write code here.\n\n"
        f"{PLANNING_RULES}\n"
        f"{hint_line}"
        f"TASK ({goal_type}): {goal}{hints}\n\n"
        f"QUALITY CHECKLIST for this kind of task (turn the relevant items into "
        f"acceptance_check values):\n{playbook}\n"
        f"{design_block}"
        f"Working directory: {ui_delegate.current_workspace_path}\n"
        f"Working directory contents:\n"
        f"{workspace_tree(ui_delegate.current_workspace_path)}\n\n"
        "Reply with ONE raw JSON object and nothing else (no prose, no code fences), "
        "exactly this shape:\n" + PLAN_SCHEMA
    )


def call_planner(ui_delegate, prompt: str) -> dict:
    """One Planner call, counted against the run's Planner-call budget."""
    ui_delegate.planner_calls = getattr(ui_delegate, "planner_calls", 0) + 1
    data = call_role("planner", prompt, notify=ui_delegate.log_terminal,
                     stop=lambda: ui_delegate._stop_requested)
    if "error" not in data:
        ui_delegate._increment_tokens(data.get("eval_count", 0) or 0)
    return data


def _planner_json(ui_delegate, prompt: str, parse):
    """Call the Planner and parse its JSON with `parse`. A malformed reply gets exactly
    one retry that quotes the validation error back. Raises PlannerFailed."""
    last_err = ""
    for attempt in (1, 2):
        ask = prompt if attempt == 1 else (
            prompt + f"\n\nYour previous reply was rejected: {last_err}\n"
                     "Reply again with ONLY the corrected JSON object.")
        data = call_planner(ui_delegate, ask)
        if "error" in data:
            raise PlannerFailed(data)
        try:
            return parse(data.get("response") or "")
        except PlanError as e:
            last_err = str(e)
            ui_delegate.log_terminal(f"Planner reply invalid ({last_err})"
                                     + (" - retrying once." if attempt == 1 else "."),
                                     tag="error")
    raise PlannerFailed({}, f"The Planner's reply was not a valid plan: {last_err}")


def generate_plan(ui_delegate, goal: str, goal_type: str, context_hints: str,
                  model: str = "", max_steps: int = 0):
    """Planning phase. The Planner decides how many steps the goal needs.

    Returns (Plan, brief). Raises PlannerFailed; never substitutes a default plan.
    """
    # Resolve the design system once, here, and hand it to both models.
    design = ""
    if _is_visual(goal_type, goal):
        if design_intel.is_available():
            ui_delegate.log_terminal("Resolving the design system (ui-ux-pro-max)...",
                                     tag="info")
            design = design_intel.design_system(goal, context_hints)
            if design:
                ui_delegate.log_terminal(
                    f"Design system resolved: {_design_headline(design)}", tag="tool")
        # Optional skill: when absent, the built-in quality bar is used silently.
    ui_delegate.design_system = design
    prompt = build_plan_prompt(ui_delegate, goal, goal_type, context_hints,
                               design_intel.format_for_prompt(design))

    ui_delegate.log_terminal("Planner: deciding what this goal needs...", tag="info")
    ui_delegate.log_ai_status("Planning", "the Planner is deciding what the goal needs")
    plan = _planner_json(ui_delegate, prompt, lambda t: Plan.from_data(extract_json(t)))
    files = list(dict.fromkeys(f for st in plan.steps for f in st.files))
    brief = {"analysis": plan.reasoning}
    if files:
        brief["files"] = "\n".join(files)
    return plan, brief


# ══════════════════════════════════════════════════════════════════════════════
#  OPTIONAL REASONING RE-ENTRY
#  The coding model owns the loop. Only when it is genuinely stuck does a
#  compact problem summary -- never the whole history -- go back to the
#  brainstorming model for guidance.
# ══════════════════════════════════════════════════════════════════════════════

MAX_CONSULTS = 2               # per run; this is a fallback, not a second loop
CONSULT_AFTER_FAILURES = 3     # consecutive failed steps before asking
CONSULT_EVIDENCE_CHARS = 1500


def consult_brainstorming(ui_delegate, model: str, goal: str, goal_type: str,
                          plan: List[str], brief: dict, problem: str) -> str:
    """Ask the brainstorming model how to get unstuck. Returns guidance text."""
    plan_text = "\n".join(plan or []) or "(no plan)"
    prompt = (
        "You are the BRAINSTORMING model of a two-model engineering agent. The "
        "CODING model is stuck. Diagnose the cause and give it a way forward.\n\n"
        f"ORIGINAL TASK ({goal_type}): {goal}\n\n"
        f"APPROVED PLAN:\n{plan_text}\n\n"
        f"{format_brief(brief)}"
        f"CURRENT PROBLEM (error output, test results and browser/DOM "
        f"observations):\n{problem[-CONSULT_EVIDENCE_CHARS:]}\n\n"
        "Reply with at most 6 short lines: the likely root cause, then the exact "
        "next actions to take. Name real files and commands. No code blocks."
    )

    ui_delegate.log_terminal("Coding model stuck - consulting the brainstorming model.",
                             tag="info")
    ui_delegate.log_ai_role_step("analyze", "Diagnose blocked implementation",
                                 role="brainstorming")
    data = call_role("reviewer", prompt, notify=ui_delegate.log_terminal,
                     stop=lambda: ui_delegate._stop_requested)
    if "error" in data:
        ui_delegate.show_llm_error(data)
        ui_delegate.log_ai_result(False, f"Brainstorming consult failed: {data['error']}")
        return ""

    ui_delegate._increment_tokens(data.get("eval_count", 0) or 0)
    text = (data.get("response") or "").strip()
    if "</think>" in text:
        text = text.split("</think>")[-1].strip()
    text = text[:1200].strip()
    ui_delegate.log_ai_result(bool(text), text or "(no guidance returned)")
    return text


# ══════════════════════════════════════════════════════════════════════════════
#  AGENT LOOP
# ══════════════════════════════════════════════════════════════════════════════

# Result prefixes that mean the tool itself refused or errored.
_FAILURE_PREFIXES = ("Tool error", "JSON parse error", "Unknown tool", "FAILED",
                     "Browser error", "File not found", "Refused to run",
                     "NOT ACCEPTED", "Command timed out", "Empty response")

# Headings browser.py emits when a page loaded but is actually broken. Without
# these a failed verification reports as a success, since the report's first
# line is the cheerful "Action 'navigate' done."
_FAILURE_MARKERS = ("PROBLEM:", "JS EXCEPTIONS", "CONSOLE ERRORS",
                    "HTTP ERRORS", "FAILED REQUESTS", "WARNING: this file")


def _step_failed(tool_json: str, result: str) -> bool:
    if not tool_json:
        return True
    return (result.startswith(_FAILURE_PREFIXES)
            or any(m in result for m in _FAILURE_MARKERS))


#: Results that mean the reply itself was unusable, rather than the action failing.
_PROTOCOL_PREFIXES = ("JSON parse error", "Unknown tool", "Empty response")


def _protocol_failed(tool_json: str, result: str) -> bool:
    return not tool_json or result.startswith(_PROTOCOL_PREFIXES)


MAX_INPUT_CHARS = 4000     # one tool result must not dominate the prompt


def _shrink(turn: str) -> str:
    if len(turn) > MAX_TURN_CHARS:
        return turn[:MAX_TURN_CHARS] + f" ... [{len(turn)} chars, trimmed from history]"
    return turn


def _cap_input(text: str) -> str:
    """Keep the newest tool result from swamping the rules that follow it.

    A read_file of a 4k-char page used to be pasted in whole, right before the
    decision point, and the model answered about the file instead of choosing a
    tool. Head and tail are kept: errors appear at either end of build output.
    """
    text = text or ""
    if len(text) <= MAX_INPUT_CHARS:
        return text
    half = MAX_INPUT_CHARS // 2
    return (f"{text[:half]}\n... [{len(text)} chars, middle trimmed] ...\n"
            f"{text[-half:]}")


def _verify_state(ui_delegate) -> dict:
    state = getattr(ui_delegate, "verify_state", None)
    return state if isinstance(state, dict) else {}


def _record_write(ui_delegate, tool_json: str, result: str):
    """Remember what the agent wrote, so the prompt can forbid re-reading it."""
    if not tool_json or not result.startswith("Written ->"):
        return
    data = parse_tool_call(tool_json) or {}
    path = data.get("path") or data.get("filepath") or data.get("file")
    if not path:
        return
    body = data.get("content") or data.get("code") or data.get("text") or ""
    ledger = getattr(ui_delegate, "written_files", None)
    if ledger is None:
        ledger = ui_delegate.written_files = {}
    ledger[os.path.basename(path)] = len(body)


def _problem_context(ui_delegate, protocol_failures: int = 0) -> str:
    """The last few failing turns only -- the planner never sees the full run."""
    tail = ui_delegate.session_history[-6:]
    body = "\n".join(_shrink(turn) for turn in tail)
    if protocol_failures:
        body += (f"\n\nThe coding model also produced {protocol_failures} reply/replies "
                 "with no valid tool call.")
    return body


#: Nudges for a coding model that answered without a usable tool call. The
#: existing loop already carries on after one; this just tells it how to recover.
PROTOCOL_RECOVERY = (
    "PROTOCOL ERROR: your last reply contained no tool call. Reply with ONE raw "
    "JSON object and nothing else, for example "
    '{"tool":"read_file","path":"index.html"}. No prose, no code fences.'
)

#: A malformed reply did no work, so it must not consume a step of the plan's
#: budget -- that is how runs used to hit the step limit with the build
#: unfinished. Capped so a model that can never emit JSON still terminates.
MAX_FREE_RETRIES = 6


def agent_loop(ui_delegate, goal: str, max_steps: int, goal_type: str,
               coding_model: str, plan: List[str] = None, context_hints: str = "",
               brainstorming_model: str = ""):
    """Coding phase: the coding model drives the tools until the plan is done."""
    current_input = f"Task Goal: {goal}"
    ui_delegate.verify_state = {"ok": False, "rejections": 0, "errors": [], "built": False}
    ui_delegate.require_verification = requires_verification(goal_type)
    ui_delegate.written_files = {}
    brief = getattr(ui_delegate, "plan_brief", None) or {}

    protocol_failures = 0      # consecutive replies with no tool call
    step_failures = 0          # consecutive failed steps, whatever the cause
    consults = 0
    free_retries = 0           # malformed replies that did not cost a step
    attempt = 1                # attempt number within the current step
    step = 0
    hit_limit = False

    try:
        while True:
            if step >= max_steps:
                hit_limit = True
                break
            if ui_delegate._stop_requested:
                ui_delegate.log_terminal("Agent stopped by user.\n")
                ui_delegate.log_ai_status("Stopped", f"halted at step {step + 1}")
                break

            retry_note = f"  (attempt {attempt})" if attempt > 1 else ""
            ui_delegate.log_terminal(f"\n--- Step {step + 1}/{max_steps}{retry_note} ---")

            full_prompt = build_system_prompt(ui_delegate, goal_type, goal, plan,
                                              context_hints, step, max_steps) + "\n\n"
            for turn in ui_delegate.session_history[-MAX_HISTORY_TURNS:]:
                full_prompt += _shrink(turn) + "\n"
            # The protocol goes last, after the tool result: a long result used
            # to sit between the rules and the decision and crowd them out.
            full_prompt += (f"User/System Output: {_cap_input(current_input)}\n\n"
                            f"{TOOL_REMINDER}\nAgent Choice:")

            response_data = call_role("coder", full_prompt, notify=ui_delegate.log_terminal,
                                      stop=lambda: ui_delegate._stop_requested)

            if "error" in response_data:
                ui_delegate.show_llm_error(response_data)
                # json.dumps so quotes/newlines in the error text can't produce invalid JSON.
                response = json.dumps({"tool": "complete",
                                       "message": f"LLM error: {response_data['error']}"})
            else:
                ui_delegate._increment_tokens(response_data.get("eval_count", 0) or 0)
                response = (response_data.get("response") or "").strip()

            # The terminal keeps a short echo; the AI Agent Mode tab holds the
            # structured, expandable version of the same response.
            echo = response if len(response) <= 400 else response[:400] + " …[truncated]"
            ui_delegate.log_terminal(f"Raw response:\n{echo}", tag="agent")

            clean = response.replace("```json", "").replace("```", "").strip()
            if "</think>" in clean:
                clean = clean.split("</think>")[-1].strip()

            # Models often narrate before emitting JSON; keep that prose to show
            # as the card's reasoning line rather than throwing it away.
            start_idx = clean.find("{")
            end_idx = clean.rfind("}")
            preamble = ""
            if start_idx != -1 and end_idx > start_idx:
                preamble = clean[:start_idx].strip()
                clean = clean[start_idx:end_idx + 1]

            ui_delegate.log_ai_step(step + 1, max_steps, clean, preamble, attempt)

            if not clean:
                result = "Empty response from the model - no tool call to run."
                ui_delegate.log_terminal(result, tag="error")
            else:
                result = execute_tool(clean, ui_delegate)

            ok = not _step_failed(clean, result)
            ui_delegate.log_ai_result(ok, result)

            turn_a = f"Agent: {clean}"
            turn_s = f"System Output: {result}"
            ui_delegate.session_history.extend([turn_a, turn_s])
            ui_delegate.current_turns.extend([turn_a, turn_s])

            if result == "COMPLETE":
                ui_delegate.log_ai_status("Complete", f"finished in {step + 1} steps")
                break

            current_input = result
            _record_write(ui_delegate, clean, result)

            # ── recovery ────────────────────────────────────────────────
            protocol = _protocol_failed(clean, result)
            if protocol:
                protocol_failures += 1
                current_input = f"{result}\n\n{PROTOCOL_RECOVERY}"
            else:
                protocol_failures = 0
            step_failures = 0 if ok else step_failures + 1

            # Only a genuinely stuck run goes back to the brainstorming model,
            # and it gets a compact problem summary rather than the history.
            # Checked before the retry branch below, so a run stuck on the
            # protocol can still get guidance instead of silently retrying.
            if (not ok and brainstorming_model
                    and step_failures >= CONSULT_AFTER_FAILURES
                    and consults < MAX_CONSULTS):
                consults += 1
                step_failures = 0
                guidance = consult_brainstorming(
                    ui_delegate, brainstorming_model, goal, goal_type, plan, brief,
                    _problem_context(ui_delegate, protocol_failures))
                if guidance:
                    current_input = (f"{current_input}\n\nGUIDANCE FROM THE "
                                     f"BRAINSTORMING MODEL (follow it):\n{guidance}")

            # A malformed reply did no work, so it does not spend a step of the
            # plan's budget -- that is how runs used to hit the step limit with
            # the build unfinished. Retries are capped so a model that can never
            # emit JSON still terminates.
            if protocol:
                if free_retries < MAX_FREE_RETRIES:
                    free_retries += 1
                    attempt += 1
                    ui_delegate.log_terminal(
                        f"Protocol failure {protocol_failures} - retrying without "
                        f"spending a step ({free_retries}/{MAX_FREE_RETRIES}).",
                        tag="error")
                    continue          # same step index, no budget consumed
                ui_delegate.log_terminal(
                    f"Protocol failure {protocol_failures} - free retries exhausted, "
                    "this one counts as a step.", tag="error")

            step += 1
            attempt = 1

        if hit_limit:
            # Say what state the work is actually in: "Failed" alone sent people
            # looking for a crash when the files were written and verified.
            verified = bool(_verify_state(ui_delegate).get("ok"))
            wrote = len(getattr(ui_delegate, "written_files", None) or {})
            status = (f"coding step limit ({max_steps}) reached · {wrote} file(s) written · "
                      + ("last browser check passed" if verified
                         else "not verified in the browser"))
            ui_delegate.log_terminal(
                f"\nCoding step limit ({max_steps}) reached without an explicit "
                f"complete. {wrote} file(s) written; "
                + ("the last browser check passed.\n" if verified
                   else "the result was not verified.\n")
                + "Raise the step slider for a build this size.\n", tag="error")
            ui_delegate.log_ai_status("Stopped" if verified else "Failed", status)
    except Exception as e:
        # Without this the worker thread died silently and the UI stayed on "RUNNING".
        ui_delegate.log_terminal(f"Agent crashed: {type(e).__name__}: {e}", tag="error")
        ui_delegate.log_ai_status("Failed", f"{type(e).__name__}: {e}")
    finally:
        try:
            append_session(ui_delegate.current_workspace_path, goal, ui_delegate.current_turns)
            ui_delegate.log_terminal(
                f"\nSession saved ({len(ui_delegate.current_turns) // 2} turns).\n")
        except Exception as e:
            ui_delegate.log_terminal(f"Could not save session: {e}", tag="error")
        ui_delegate.set_running(False)


# ══════════════════════════════════════════════════════════════════════════════
#  THREAD ENTRY POINTS
# ══════════════════════════════════════════════════════════════════════════════

def start_planning_thread(ui_delegate, goal: str, max_steps: int, goal_type: str,
                          context_hints: str):
    """Brainstorm on a worker thread, then hand the plan back for approval."""
    # Tk access must happen on the main thread, so resolve the role here.
    model = ui_delegate.get_brainstorming_model()

    def task():
        brief = {}
        try:
            plan, brief = generate_plan(ui_delegate, goal, goal_type, context_hints,
                                        model, max_steps)
        except PlannerFailed as e:
            ui_delegate.show_planner_failure(e.data, e.reason, goal, max_steps,
                                             goal_type, context_hints)
            return
        except Exception as e:
            ui_delegate.show_planner_failure({}, f"Unexpected Planner error: {e}", goal,
                                             max_steps, goal_type, context_hints)
            return
        ui_delegate.plan_brief = brief
        ui_delegate.show_plan(plan, goal, max_steps, goal_type, context_hints, brief)

    threading.Thread(target=task, daemon=True).start()


def start_agent_thread(ui_delegate, goal: str, max_steps: int, goal_type: str,
                       plan: List[str] = None, context_hints: str = ""):
    # Tk access must happen on the main thread, so resolve both roles here.
    coding_model = ui_delegate.get_coding_model()
    brainstorming_model = ui_delegate.get_brainstorming_model()
    t = threading.Thread(target=agent_loop,
                         args=(ui_delegate, goal, max_steps, goal_type, coding_model,
                               plan, context_hints, brainstorming_model),
                         daemon=True)
    t.start()
    return t
