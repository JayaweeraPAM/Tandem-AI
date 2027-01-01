import os
import re
import json
import time
import threading
from pathlib import Path
from typing import List
from memory import build_memory_context, append_session
from llm import call_role
from tools import execute_tool, parse_tool_call
import design_intel
from monitor import bus
import design_skill
import design_brief
import handoff
import images
import coder_assist
import llm
import file_mode
import lint
import verifier
import reply_parse
import step_check
import agent_tools
import reactbits as rb
import motion_web
import autofix
import settings as _settings
from plan import (ACTIVE, DONE, FAILED, PENDING, Plan, PlanError, extract_json,
                  parse_ops_reply, read_sections)

# Keeps the prompt from growing without bound over a long session.
MAX_HISTORY_TURNS = 24
COMPACT_CHAT_TURNS = 4        # real chat-role turns kept for a small model
MAX_PROMPT_CHARS = 14000       # total prompt budget for the tool loop
MAX_READS_PER_STEP = 2
MAX_VERIFY_FIX_ROUNDS = 3
FILE_MAX_TOKENS = 6144           # a full page needs more room than a tool call
MAX_CONTINUATIONS = 3
MAX_WRITES_PER_FILE = 3       # first write + 2 rewrites, then the Brain steps in
COMPACT_HISTORY_TURNS = 6      # a 7B model needs a short, recent history
COMPACT_TURN_CHARS = 500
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

IMAGES - the Planner searched licensed photo libraries for each content item
and section; the engine lists them as IMAGES (exact <img> markup) and puts
each item's own photo in its data ("image", "image_alt"). So:

- Use ONLY the photos listed in IMAGES or in an item's "image" field, each one
  exactly where it says (an item's photo goes in THAT item's card). Never
  write any other image URL or file name, never a placeholder service
  (loremflickr, picsum, placehold, source.unsplash.com): they show the wrong
  picture or nothing at all.
- No photo listed for a surface (hero, banner, empty state, decorative panel)?
  Build it from CSS gradients using the palette tokens, plus inline SVG
  shapes/patterns and real type. That always matches the brand.
- Any photo placed BEHIND text needs a gradient scrim over it (the listed
  --overlay-<id> token when there is one), or the text fails contrast.
- EVERY <img> gets width/height (or aspect-ratio) to reserve space, real alt
  text, loading="lazy" below the fold, and object-fit: cover; cards share one
  aspect ratio.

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
1. {"tool":"write_file","path":"src/App.jsx","content":"...complete file..."}   (new files / full rewrites)
2. {"tool":"edit_file","path":"src/App.jsx","old_string":"exact text now in the file","new_string":"its replacement"}
   Changes one exact, unique piece of an EXISTING file. Prefer it over rewriting a file. old_string must match the
   current text exactly once; add surrounding lines if it is not unique, or "replace_all":true for every occurrence.
3. {"tool":"read_file","path":"src/App.jsx"}
4. {"tool":"grep","pattern":"addEventListener\\(","glob":"*.js","mode":"content"}   (find lines; mode files|content|count)
   {"tool":"glob","pattern":"src/**/*.jsx"}                                             (find files by name)
5. {"tool":"run_command","command":"npm install"}   (build/test commands run; others may ask the user first)
6. {"tool":"browser_action","action":"navigate","url_or_path":"dist/index.html"}
   {"tool":"browser_action","action":"click","selector":"#buy","url_or_path":"dist/index.html"}
7. {"tool":"step_done","message":"what you did for the current step and how you checked it"}

Rules:
- No markdown, no code fences, no commentary - JSON only.
- One tool per response. Paths are relative to the working directory.
- Call step_done only after the current step's acceptance check is met. The Planner decides when the whole job is finished.
"""


ADD_COMPONENT_TOOL = ('6. {"tool":"add_component","ids":["Aurora","SplitText"]}   '
                      '(installs real React Bits components; never hand-write them)\n')
ADD_COMPONENT_REMINDER = '  {"tool":"add_component","ids":["..."]}\n'


def tools_block(ui_delegate) -> str:
    ctx = getattr(ui_delegate, "design_ctx", None) or {}
    if not ctx.get("use_rb"):
        return TOOLS_BLOCK
    return TOOLS_BLOCK.replace("\nRules:", "\n" + ADD_COMPONENT_TOOL + "\nRules:", 1)


def tool_reminder(ui_delegate) -> str:
    ctx = getattr(ui_delegate, "design_ctx", None) or {}
    if not ctx.get("use_rb"):
        return TOOL_REMINDER
    return TOOL_REMINDER.rstrip("\n") + "\n" + ADD_COMPONENT_REMINDER


#: Repeated immediately before "Agent Choice:" so a long tool result can never
#: push the protocol out of the model's immediate attention. A prompt dominated
#: by echoed file content was the cause of the off-protocol and reasoning-only
#: replies that used to burn steps.
TOOL_REMINDER = """--- REPLY FORMAT (this overrides anything above) ---
Reply with ONE raw JSON object and NOTHING else. Start with { and end with }.
Do not narrate, do not think out loud, do not use code fences.
  {"tool":"edit_file","path":"...","old_string":"exact current text","new_string":"replacement"}
  {"tool":"write_file","path":"...","content":"...complete file..."}
  {"tool":"read_file","path":"..."}
  {"tool":"grep","pattern":"regex","glob":"*.css"}
  {"tool":"glob","pattern":"*.js"}
  {"tool":"run_command","command":"..."}
  {"tool":"browser_action","action":"navigate","url_or_path":"..."}
  {"tool":"step_done","message":"..."}
To change an EXISTING file use edit_file (small exact replacement); write_file is for new files or full rewrites.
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
                        plan=None, context_hints: str = "", step=None) -> str:
    workspace = ui_delegate.current_workspace_path
    tree = workspace_tree(workspace)
    mem_ctx = build_memory_context(workspace)
    playbook = PLAYBOOKS.get(goal_type, "")

    plan_block = ""
    if plan is not None and hasattr(plan, "state_text"):
        plan_block = ("PLAN (managed by the Planner; you work on ONE step at a time):\n"
                      + plan.state_text() + "\n\n")
    elif plan:
        plan_block = "APPROVED PLAN:\n" + "\n".join(f"  {line}" for line in plan) + "\n\n"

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
    if step is not None:
        progress = (f"CURRENT STEP {step.id}: {step.title}\n"
                    f"  Instruction: {step.instruction}\n"
                    + (f"  Files: {', '.join(step.files)}\n" if step.files else "")
                    + (f"  Acceptance check: {step.acceptance_check}\n" if step.acceptance_check else "")
                    + "Work ONLY on this step. When its acceptance check is met, reply with "
                      '{"tool":"step_done","message":"what you did and how you checked it"}.\n')

    # Design skill + React Bits (only for visual goals, and only when switched on)
    ctx = getattr(ui_delegate, "design_ctx", None) or {}
    design_extra = ""
    brief_values = getattr(ui_delegate, "design_brief", None)
    if brief_values:      # the Coder gets the extracted VALUES, never the playbook prose
        design_extra += ("DESIGN VALUES (use exactly):\n" + design_brief.root_css(
            brief_values, getattr(ui_delegate, "image_result", None)) + "\n" + design_brief.COMPONENT_VALUES + "\n"
            + images.markup_block(getattr(ui_delegate, "image_result", None) or {},
                                  getattr(ui_delegate, "image_needs", None)) + "\n\n")
    elif ctx.get("use_skill"):
        design_extra += "DESIGN PLAYBOOK (follow it):\n" + design_skill.skill_text() + "\n\n"
    if step is not None and (getattr(ui_delegate, "file_map", None) or getattr(ui_delegate, "ui_brief", None)):
        hand = handoff.coder_block((step.files or [""])[0], getattr(ui_delegate, "file_map", None) or [],
                                   getattr(ui_delegate, "ui_brief", None))
        if hand:
            design_extra += hand + "\n\n"
    if ctx.get("use_rb") and plan is not None and getattr(plan, "sections", None):
        design_extra += ("REACT BITS (these rules override STEP 0 and OPTION B above for this build):\n"
                         + rb.CODER_RULES + "\n"
                         + rb.coder_components_block(plan.sections))

    state = getattr(ui_delegate, "verify_state", {}) or {}
    if requires_verification(goal_type):
        # Verification belongs to the ENGINE (build + 4-viewport browser table) and to the Reviewer, who
        # diagnoses what it measured. The Coder writes code; it is never asked to build or to drive the
        # browser, because a model checking its own work reports success it has not earned.
        if state.get("ok"):
            verify_block = "VERIFICATION STATUS: the engine's browser check PASSED. Your steps may finish.\n"
        elif state.get("errors"):
            verify_block = ("VERIFICATION STATUS: the engine's browser check FAILED:\n"
                            + "\n".join(f"  - {e}" for e in state["errors"][:6])
                            + "\nFix these in the code before calling step_done.\n")
        else:
            verify_block = ("VERIFICATION STATUS: not verified yet. The ENGINE builds the project and checks "
                            "it in a real browser, and the Reviewer diagnoses any failure for you. Do not run "
                            "the build and do not open the browser yourself: just write the code for this "
                            "step and call step_done.\n")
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
        f"{agent_tools.project_instructions(workspace)}"
        f"{design_extra}"
        f"{tools_block(ui_delegate)}"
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
    from coding_engine import fullstack
    full = fullstack.detect(goal, "", goal_type)
    if full:
        return full["frontend"] != "none"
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
    "4. Verify in the browser (the engine runs this check; no coder work in this step).",
    "5. Fix every console error, broken asset or blank/misaligned section the check reported.",
    "6. Complete once the page loads clean with real content.",
]

REACT_WEB_PLAN = [
    "1. Write package.json and vite.config.js with base './'.",
    "2. Write index.html with the #root mount point and module script.",
    "3. Write src/main.jsx, src/App.jsx and each component file in full.",
    "4. Verify the build and the page (the engine runs npm install, npm run build and the browser "
    "check; no coder work in this step).",
    "5. Fix every build error / console error / blank render the check reported.",
    "6. Complete once the page builds and loads clean with real content.",
]

UNDECIDED_WEB_PLAN = [
    "1. Decide the stack from the goal (static HTML/CSS/JS unless it needs a component app).",
    "2. Write the project files in full for that stack.",
    "3. Verify the result (the engine builds it if the stack needs it and checks it in the browser).",
    "4. Fix every build error / console error / blank render the check reported.",
    "5. Complete once the page loads clean with real content.",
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
    from coding_engine import fullstack
    from coding_engine import stack
    if fullstack.detect(goal, context_hints) or stack.wanted(goal, context_hints):
        return "framework"                           # a server needs npm, also behind a plain HTML page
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
    "- Include dependency install and build only when they apply. Browser verification is an ENGINE gate: "
    "add one single final step titled 'Verify in the browser' with a one-line instruction. NEVER put a "
    "viewport / accessibility / aria checklist into a Coder step.\n"
    "- Keep each step's instruction to about 8 requirements or fewer. Split a big file by concern across "
    "steps (e.g. tokens and reset, then layout, then responsive and menu styles); the later steps are explicit "
    "'append' steps for the same file with a different scope. NEVER add two pending steps that create the "
    "same file.\n"
)


def design_context(goal_type: str, goal: str, context_hints: str = "") -> dict:
    """Which design aids apply to THIS build. Read once per run so the planner and the coder
    agree. Everything is off for non-visual goals and when the toggles are off."""
    S = _settings.get()
    visual = _is_visual(goal_type, goal)
    stack = detect_stack(goal, context_hints)
    budget = S.reactbits_budget()
    disabled = S.disabled_components()
    allowed = [i for i in rb.ids() if i not in disabled]
    use_rb = bool(visual and stack != "static" and allowed and budget["max"] > 0)
    use_skill = bool(visual and design_skill.skill_text())
    return {"visual": visual, "use_skill": use_skill, "use_rb": use_rb, "budget": budget,
            "allowed": allowed, "tier": S.tier, "tier_label": S.tier_labels().get(S.tier, S.tier)}


def validate_components(plan: Plan, ctx: dict) -> None:
    """Enforce the tier's React Bits budget on the Planner's `sections`. Raises PlanError."""
    b, allowed = ctx["budget"], set(ctx["allowed"])
    used = list(dict.fromkeys(c for s in plan.sections for c in s["components"]))
    bad = [c for c in used if c not in allowed]
    if bad:
        raise PlanError(f"unknown or disabled component id(s) {bad}; use ONLY ids from the list")
    if len(used) > b["max"]:
        raise PlanError(f"the plan uses {len(used)} distinct components but this tier allows at most {b['max']}")
    if len(used) < b["min"]:
        raise PlanError(f"the plan uses {len(used)} distinct components but this tier needs at least {b['min']}")
    heavy = [c for c in used if rb.is_heavy(c)]
    if len(heavy) > b["max_heavy"]:
        raise PlanError(f"the plan uses {len(heavy)} heavy components {heavy} but at most "
                        f"{b['max_heavy']} are allowed")


def _planner_content(ui, goal: str, plan, design: str) -> dict:
    """The plan came back without "content": one short, single-purpose Planner call writes it (site copy + every
    item with its full text), so the Coder lays out real content instead of inventing thin filler. {} on failure:
    the build continues, the Coder then writes the copy itself."""
    files = list(dict.fromkeys(f for st in plan.steps for f in st.files)) or ["index.html"]
    ui.log_terminal("Planner: writing the site content (copy and items)...", tag="info")
    bus.set_step("content", "Content", "planning")
    try:
        data = call_role("planner", design_brief.content_prompt(goal, files, design),
                         notify=ui.log_terminal, stop=lambda: ui._stop_requested, **_planner_speed(ui))
    except Exception as e:                      # a content call is an improvement, never a reason to fail the run
        ui.log_terminal(f"Content call failed ({e}); the Coder writes the copy", tag="info")
        return {}
    ui.planner_calls = getattr(ui, "planner_calls", 0) + 1
    ui._increment_tokens(int(data.get("eval_count") or 0))
    if "error" in data:
        ui.log_terminal(f"Content call failed ({str(data['error'])[:120]}); the Coder writes the copy", tag="info")
        return {}
    try:
        got = extract_json(data.get("response") or "")
    except Exception:
        got = {}
    content = got.get("content") if isinstance(got.get("content"), dict) else (got if "site_name" in got else {})
    if not isinstance(content, dict) or not (content.get("items") or content.get("blocks") or content.get("tagline")):
        ui.log_terminal("The content reply had no usable content; the Coder writes the copy", tag="info")
        return {}
    return content


def parse_plan_reply(text: str, ctx: dict) -> Plan:
    data = extract_json(text)
    plan = Plan.from_data(data, shared_files=bool(ctx.get("shared_files")))
    plan.design_brief_raw = data.get("design_brief")
    plan.image_needs_raw = data.get("image_needs")
    plan.content_raw = data.get("content") if isinstance(data.get("content"), dict) else None
    plan.file_map_raw = data.get("file_map")
    plan.ui_brief_raw = data.get("ui_brief")
    if ctx.get("use_rb"):
        plan.sections = read_sections(data)
        # no components planned: the run builds without React Bits (see run_agent) instead of failing the plan
        if any(s["components"] for s in plan.sections):
            validate_components(plan, ctx)
    return plan


STATIC_RULES = (
    "PLAIN HTML/CSS/JS RULES: name the stylesheet style.css and the script script.js exactly (never style.js). "
    "Say \"classes are defined in style.css; no utility frameworks (no Tailwind)\" in the instructions. "
    "Colors and spacing come from CSS custom properties in :root in style.css. Photos come ONLY from the "
    "engine's IMAGES list (fetched from your image_needs); where no photo is listed use CSS gradients or inline "
    "SVG, never a missing image file or a placeholder service. List the files of each step in \"files\".\n\n")


# Claude Code web builds: Tandem's base kit already holds the layout, components and behaviour, and the coder gets
# the wireframe, content and photos separately. A plan that spells CSS/JS out in its instructions cost 16k output
# tokens (10 min on a free model) and, with one stray backslash, a full second attempt.
COMPACT_RULES = (
    "COMPACT PLAN: the coding engine builds from a ready base kit (layout, header/hamburger, hero, cards, chips, "
    "strip, form validation, reveal animations are already written). Give 3-7 steps. Every step still has all its "
    "fields, including \"instruction\": one or two plain sentences saying WHAT the step delivers (sections, copy, "
    "which photos). Inside step instructions only: never CSS, JS, HTML, regexes or code of any kind, and no hex "
    "colours or pixel values. That rule does NOT apply to design_brief: it is required and must carry the exact "
    "fonts and palette hex values the user's request implies (e.g. espresso brown, cream and sage with a serif "
    "display font). Keep content, design_brief, image_needs, file_map and ui_brief as specified.\n\n")


# The same for an app (React, Express...): there is no page kit, but Claude Code still gets the whole spec at once.
# Without this a task manager came back as 21 steps and 25k characters.
APP_COMPACT_RULES = (
    "COMPACT PLAN: one capable coding engine reads this whole plan at once and writes all the code. Give 4-8 steps, "
    "each a complete layer or feature (server and models, API routes, pages...), never one step per file. Every step "
    "still has all its fields; \"instruction\" is one to three plain sentences, and the API CONTRACT where one is asked "
    "for. Never CSS, JS, HTML or code of any kind in a step. design_brief stays required with the exact fonts and "
    "palette hex values. In file_map give each file once, with a purpose of at most 10 words.\n\n")


def build_plan_prompt(ui_delegate, goal: str, goal_type: str, context_hints: str,
                      design_block: str = "", ctx: dict = None) -> str:
    ctx = ctx or {}
    design_text = ""
    if ctx.get("use_skill"):
        design_text += "DESIGN PLAYBOOK (follow it):\n" + design_skill.skill_text() + "\n\n"
    if ctx.get("use_rb"):
        design_text += rb.planner_block(ctx["budget"], ctx["tier_label"], ctx["allowed"])
    playbook = PLAYBOOKS.get(goal_type, "")
    hints = f"\nExtra context from the user: {context_hints}" if context_hints else ""
    size_hint = _settings.get().planning_hint()
    from coding_engine import fullstack, product_look, stack
    full = fullstack.detect(goal, context_hints, goal_type)
    hint_line = (f"SIZE HINT for this plan (a hint for how big this kind of job usually is, "
                 f"NOT a limit): {size_hint}\n\n" if size_hint else "")
    return (
        "You are the PLANNER of a two-model engineering agent. You decide what has to "
        "happen and in what order; a separate CODING model carries each step out with "
        "write_file, read_file, run_command and a real browser. You do not write code here.\n\n"
        f"{PLANNING_RULES}\n"
        f"{STATIC_RULES if detect_stack(goal, context_hints) == 'static' else ''}"
        f"{ {'app': APP_COMPACT_RULES, True: COMPACT_RULES}.get(getattr(ui_delegate, 'plan_compact', False), '')}"
        f"{fullstack.planner_rules(full) if full else ''}"
        f"{stack.planner_rules(stack.wanted(goal, context_hints, goal_type))}"
        f"{hint_line}"
        f"TASK ({goal_type}): {goal}{hints}\n\n"
        f"{agent_tools.project_instructions(ui_delegate.current_workspace_path)}"
        f"QUALITY CHECKLIST for this kind of task (turn the relevant items into "
        f"acceptance_check values):\n{playbook}\n"
        f"{design_block}"
        f"{design_text}"
        f"{design_brief.PLANNER_BLOCK if ctx.get('visual') else ''}"
        f"{handoff.PLANNER_BLOCK if ctx.get('visual') else ''}"
        f"{product_look.PLANNER_RULES if ctx.get('visual') and product_look.is_software(goal, goal_type) else ''}"
        f"Working directory: {ui_delegate.current_workspace_path}\n"
        f"Working directory contents:\n"
        f"{workspace_tree(ui_delegate.current_workspace_path)}\n\n"
        "Reply with ONE raw JSON object and nothing else (no prose, no code fences), "
        "exactly this shape:\n" + PLAN_SCHEMA
        + ("\nThe same object must ALSO have these top-level keys, as specified above: design_brief, content, "
           "image_needs, file_map, ui_brief." if ctx.get("visual") and getattr(ui_delegate, "plan_compact", False) else "")
    )


def _planner_speed(ui) -> dict:
    """A Claude Code build uses the plan as a brief, and the coder does its own reasoning. A free reasoning model spent
    3-4 minutes thinking per Planner call, so there it answers directly."""
    return {"think": False} if getattr(ui, "plan_fast", False) else {}


def call_planner(ui_delegate, prompt: str) -> dict:
    """One Planner call, counted against the run's Planner-call budget."""
    ui_delegate.planner_calls = getattr(ui_delegate, "planner_calls", 0) + 1
    data = call_role("planner", prompt, notify=ui_delegate.log_terminal,
                     stop=lambda: ui_delegate._stop_requested, **_planner_speed(ui_delegate))
    eff_count(ui_delegate, "planner", data)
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
                  model: str = ""):
    """Planning phase. The Planner decides how many steps the goal needs.

    Returns (Plan, brief). Raises PlannerFailed; never substitutes a default plan.
    """
    ui_delegate.eff = {"phase_s": {}}                 # a new run: fresh efficiency counters
    plan_t0 = time.time()
    # hooks: SessionStart / UserPromptSubmit may add context, and UserPromptSubmit may refuse the goal
    import hooks
    ws_h = ui_delegate.current_workspace_path
    base = {"goal": goal, "goal_type": goal_type, "session_id": getattr(ui_delegate, "session_id", "")}
    ask = getattr(ui_delegate, "ask_user", None)
    extra = []
    for ev in ("SessionStart", "UserPromptSubmit"):
        out = hooks.fire(ev, ws_h, base, ask=ask, log=lambda m: ui_delegate.log_terminal(m, tag="info"))
        if out.blocked:
            raise PlannerFailed({}, f"A {ev} hook refused this goal: {out.reason[:500]}")
        if out.context_text():
            extra.append(out.context_text())
    if extra:
        context_hints = (context_hints + "\n\n" if context_hints else "") + "From your hooks:\n" + "\n".join(extra)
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
    ctx = design_context(goal_type, goal, context_hints)
    ctx["shared_files"] = bool(getattr(ui_delegate, "plan_fast", False))
    ui_delegate.design_ctx = ctx
    prompt = build_plan_prompt(ui_delegate, goal, goal_type, context_hints,
                               design_intel.format_for_prompt(design), ctx)

    bus.set_step("plan", "Plan creation", "planning")
    ui_delegate.log_terminal("Planner: deciding what this goal needs...", tag="info")
    ui_delegate.log_ai_status("Planning", "the Planner is deciding what the goal needs")
    plan = _planner_json(ui_delegate, prompt, lambda t: parse_plan_reply(t, ctx))
    ui_delegate.design_brief, ui_delegate.image_needs, ui_delegate.image_result = None, [], None
    ui_delegate.site_content = None
    ui_delegate.file_map, ui_delegate.ui_brief = [], None
    ui_delegate.no_photos = False
    if ctx.get("visual"):
        from coding_engine import product_look
        content = getattr(plan, "content_raw", None) or _planner_content(ui_delegate, goal, plan, design or "")
        # what the Planner leaves out of the brief comes from the UI/UX Pro Max design system for THIS build
        b, needs, notes = design_brief.validate(getattr(plan, "design_brief_raw", None),
                                                getattr(plan, "image_needs_raw", None), design or "", content)
        if content:
            # every content item gets a photo of its OWN subject: what the Planner did not cover is derived from
            # the item's title / place
            from coding_engine import image_fix
            before = len(needs)
            needs = image_fix.fill_item_needs(goal, content, needs, limit=design_brief.MAX_NEEDS)
            if len(needs) > before:
                notes.append(f"{len(needs) - before} image need(s) added for content items the Planner gave no photo")
        needs = product_look.without_people(needs, content)
        software = product_look.is_software(goal, goal_type)
        if software:
            ui_delegate.no_photos, needs = True, []
            notes += product_look.refine(b, design or "", f"{goal} {context_hints or ''}")
            notes.append("software product: drawn previews of the app instead of stock photos")
        notes += design_brief.honour(b, f"{goal}\n{context_hints or ''}", software)
        ui_delegate.design_brief, ui_delegate.image_needs = b, needs
        fm, fm_notes = handoff.validate_file_map(getattr(plan, "file_map_raw", None), plan,
                                                 static=detect_stack(goal, context_hints) == "static")
        ub, ub_notes = handoff.validate_ui_brief(getattr(plan, "ui_brief_raw", None))
        if getattr(plan, "file_map_raw", None) is None:
            fm_notes.append("the Planner gave no file_map; derived from the plan's steps")
        if ub is None and getattr(plan, "ui_brief_raw", None) is None:
            ub_notes.append("the Planner gave no ui_brief")
        plan.file_map, plan.ui_brief = fm, ub
        ui_delegate.file_map, ui_delegate.ui_brief = fm, ub
        notes += fm_notes + ub_notes
        if content:
            ui_delegate.site_content = content
            plan.site_content = content                 # step checks verify the items reach the data array
            n_items = len(content.get("items") or []) if isinstance(content.get("items"), list) else 0
            ui_delegate.log_terminal(f"Content from the Planner: {content.get('site_name') or 'site copy'}"
                                     + (f", {n_items} items" if n_items else ""), tag="tool")
        else:
            notes.append("the Planner wrote no content; the Coder writes the copy itself")
        for n in notes:
            ui_delegate.log_terminal("Design brief: " + n, tag="info")
        ui_delegate.log_terminal("Design brief: " + b["fonts"]["display"] + " + " + b["fonts"]["body"] + "; contrast "
                                 + ", ".join(f"{f}/{g} {c}:1" for f, g, c in b["contrast"])
                                 + (f"; images: {design_brief.needs_summary(needs)}" if needs else ""), tag="tool")
    _eff(ui_delegate).setdefault("phase_s", {})["plan"] = round(time.time() - plan_t0, 1)
    files = list(dict.fromkeys(f for st in plan.steps for f in st.files))
    brief = {"analysis": plan.reasoning}
    if files:
        brief["files"] = "\n".join(files)
    return plan, brief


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


# ══════════════════════════════════════════════════════════════════════════════
#  LIVING PLAN
#  The Planner owns the plan; the coder works one plan step at a time. The
#  Planner is called only at plan creation, after a step that failed its local
#  retries, at milestones, every N completed steps, and to confirm completion.
# ══════════════════════════════════════════════════════════════════════════════

LOCAL_RETRIES = 2              # coder retries of a failed step before the Planner is asked
ATTEMPT_FAIL_AFTER = 3         # consecutive failed tool calls that fail one attempt
STEP_TOOL_CALL_CAP = 30        # tool calls in one attempt before it counts as failed
MAX_FINAL_NUDGES = 2           # Planner replies that neither finish nor add work
VERIFY_TAIL_CHARS = 1500

REPLAN_OPS = """Reply with ONE raw JSON object and nothing else:
{"ops": [ <one or more operations> ], "note": "<one short sentence>"}
Operations (use only these):
  {"op":"continue"}                                  the plan is still right
  {"op":"add_step","after":"<step id or null>","step":{"title":"..","instruction":"..","files":[],"acceptance_check":"..","depends_on":[]}}
  {"op":"split_step","id":"<step id>","into":[{"title":"..","instruction":"..","files":[],"acceptance_check":"..","depends_on":[]}, ...]}
  {"op":"drop_step","id":"<step id>","reason":".."}
  {"op":"reorder","order":["<pending step ids in the new order>"]}
  {"op":"mark_done","id":"<step id>","note":".."}
  {"op":"done","summary":"<what was built and how it was verified>"}   ONLY when every step is done and the acceptance checks passed"""


class RunStopped(Exception):
    """Unwinds the run: the user pressed Stop or declined to continue past a limit."""


class RunState:
    """Counters the safety limits are measured against."""

    def __init__(self):
        self.started = time.time()
        self.steps_started = 0
        self.consecutive_failures = 0
        self.tool_calls = 0
        self.bonus = {"max_steps": 0, "max_planner_calls": 0, "max_runtime_min": 0,
                      "max_consecutive_failures": 0}


def limit_hit(ui, st: RunState, only=None):
    """(limit_name, message) when a safety limit is reached, else None. `only` restricts
    the check to some limits (inside a step only the runtime limit can newly trip)."""
    s = _settings.get().safety()
    b = st.bonus
    lim = {k: s[k] + b[k] for k in s}
    want = (lambda k: only is None or k in only)
    if want("max_steps") and st.steps_started >= lim["max_steps"]:
        return "max_steps", f"The run has started {st.steps_started} steps (limit {lim['max_steps']:g})."
    if want("max_planner_calls") and getattr(ui, "planner_calls", 0) >= lim["max_planner_calls"]:
        return "max_planner_calls", (f"The Planner has been called {ui.planner_calls} times "
                                     f"(limit {lim['max_planner_calls']:g}).")
    minutes = (time.time() - st.started) / 60
    if want("max_runtime_min") and minutes >= lim["max_runtime_min"]:
        return "max_runtime_min", (f"The run has been going for {minutes:.0f} minutes "
                                   f"(limit {lim['max_runtime_min']:g}).")
    if want("max_consecutive_failures") and st.consecutive_failures >= lim["max_consecutive_failures"]:
        return "max_consecutive_failures", (f"{st.consecutive_failures} steps in a row have "
                                            f"failed (limit {lim['max_consecutive_failures']:g}).")
    return None


def enforce_limits(ui, st: RunState, only=None) -> None:
    """Pause and ask when a limit is hit. Continue extends that limit by its own
    base amount; Stop ends the run. The plan is never silently truncated."""
    while True:
        hit = limit_hit(ui, st, only)
        if not hit:
            return
        name, msg = hit
        ui.log_terminal(f"Safety limit: {msg}", tag="error")
        choice = ui.ask_user("Limit reached", f"{msg}\n\nLimit reached. Continue / Stop",
                             ["Continue", "Stop"])
        if choice != "Continue":
            raise RunStopped(msg)
        base = _settings.get().safety()[name]
        if name == "max_consecutive_failures":
            st.consecutive_failures = 0
        else:
            st.bonus[name] += base
        ui.log_terminal(f"Continuing past the {name.replace('_', ' ')} limit.", tag="info")


def _tail(text: str, n: int = VERIFY_TAIL_CHARS) -> str:
    text = (text or "").strip()
    return text if len(text) <= n else "..." + text[-n:]


def live_hints(ui, fallback: str = "") -> str:
    """The context hints as they are right now. The user can edit them mid-run; the latest text
    reaches the Planner at its next review and the Coder on its next call."""
    h = getattr(ui, "live_hints", None)
    return fallback if h is None else h


def _hints_line(ui) -> str:
    h = live_hints(ui, "").strip()
    return f"USER CONTEXT HINTS (latest, follow them): {h}\n\n" if h else ""


def build_replan_prompt(ui, goal: str, goal_type: str, plan: Plan, trigger: str,
                        last: dict) -> str:
    """Only what the Planner needs: the plan state, the verify output tail and a
    one-line summary of the changes (plus the goal, truncated, so it can judge)."""
    verify_line = ""
    if requires_verification(goal_type):
        ok = (_verify_state(ui) or {}).get("ok")
        verify_line = ("BROWSER VERIFICATION: last check PASSED.\n" if ok
                       else "BROWSER VERIFICATION: not passed yet - do not declare done.\n")
    final = ("All steps are done. If the acceptance checks pass, reply with a single "
             "`done` operation and a summary. If something is missing, add steps.\n"
             if trigger == "final" else "")
    return (
        "You are the PLANNER of a two-model engineering agent. A run is in progress; the "
        "CODING model executes your plan one step at a time. Review the state below and "
        "adjust the plan only if needed. Prefer {\"op\":\"continue\"} when the plan is "
        "still right; do not pad the plan.\n\n"
        f"GOAL ({goal_type}): {goal[:300]}\n\n"
        f"{_hints_line(ui)}"
        f"{plan.state_text()}\n\n"
        f"WHY YOU ARE BEING CALLED: {trigger}\n"
        f"LAST STEP: {last.get('step', '-')} -> {last.get('status', '-')}\n"
        f"CHANGES: {last.get('changes') or 'none recorded'}\n"
        f"{verify_line}"
        f"VERIFY OUTPUT (tail):\n{_tail(last.get('verify_tail', '')) or '(none)'}\n\n"
        f"{final}{REPLAN_OPS}"
    )


def replan(ui, st: RunState, goal: str, goal_type: str, plan: Plan, trigger: str,
           last: dict) -> bool:
    """One Planner review. Applies its operations, logs each change as a card and
    refreshes the checklist. Returns False if the user chose to skip replanning."""
    enforce_limits(ui, st, only=("max_planner_calls", "max_runtime_min"))
    bus.set_step("review", f"Planner review \u00b7 {trigger}", "review")
    prompt = build_replan_prompt(ui, goal, goal_type, plan, trigger, last)
    ui.log_ai_status("Planning", f"Planner reviewing the plan ({trigger})")
    while True:
        try:
            ops, note = _planner_json(ui, prompt, parse_ops_reply)
            break
        except PlannerFailed as e:
            if e.data.get("error_card"):
                ui.show_llm_error(e.data)
            msg = (e.data.get("error") if e.data else e.reason) or "unknown error"
            choice = ui.ask_user("Planner failed",
                                 f"The Planner could not review the plan:\n{msg}",
                                 ["Retry", "Skip replanning", "Stop"])
            if choice == "Retry":
                continue
            if choice == "Skip replanning":
                ui.log_terminal("Replanning skipped; carrying on with the current plan.",
                                tag="error")
                return False
            raise RunStopped("Planner unavailable")
    for kind, text in plan.apply_ops(ops):
        ui.log_plan_change(kind, text)
    if note:
        ui.log_terminal(f"Planner: {note}")
    ui.update_checklist(plan)
    return True


def _is_build(tool_json: str) -> bool:
    d = parse_tool_call(tool_json) or {}
    cmd = str(d.get("command") or "")
    return d.get("tool") == "run_command" and bool(re.search(r"\bbuild\b", cmd))


TRUNCATED_LENGTH_MSG = ("JSON parse error: your reply hit the output limit and was cut off (done_reason=length). "
                        "Resend with the file split into smaller files (under ~100 lines each), one per reply.")


def _compact_turn(tname: str, tdata: dict, result: str, ok: bool, pr=None, bad_note: str = ""):
    """One chat turn for the history: a COMPACT record, never the model's raw (maybe truncated) output."""
    if bad_note:
        return "(your previous reply was not a usable tool call)", bad_note[:500]
    if tname == "write_file":
        body = str(tdata.get("content") or "")
        a = f"write_file {tdata.get('path', '')}: {len(body)} chars"
        u = "OK" if ok and result.startswith("Written ->") else result[:500]
        return a, u
    target = tdata.get("path") or tdata.get("command") or tdata.get("action") or ""
    return f"{tname} {str(target)[:120]}".strip(), result[:300]


def _history_record(tname: str, tdata: dict, result: str) -> str:
    """The text stored in session_history (memory + the non-compact prompt): never full file content."""
    if tname == "write_file":
        return f"Agent: write_file {tdata.get('path', '')} ({len(str(tdata.get('content') or ''))} chars)"
    return f"Agent: {tname} {str(tdata.get('path') or tdata.get('command') or tdata.get('action') or '')[:120]}"


VERIFY_RX = re.compile(r"\b(verify|verification|browser check|check .{0,40}browser|test .{0,40}viewports?)", re.IGNORECASE)


def is_verify_step(step) -> bool:
    """A step that only verifies (no files): the engine runs it as a gate."""
    return not [f for f in (step.files or []) if f and f.strip()] and bool(VERIFY_RX.search(step.title or ""))


def _guarded_execute(ui, step, tname: str, tdata: dict, clean: str) -> str:
    """execute_tool plus the read guard: no repeated read of an unchanged file, at most 2 reads per step."""
    if tname == "read_file":
        ws = ui.current_workspace_path
        p = str(tdata.get("path") or "")
        full = p if os.path.isabs(p) else os.path.join(ws, p)
        try:
            sig = (os.path.getmtime(full), os.path.getsize(full))
        except OSError:
            sig = None
        reads = getattr(ui, "_reads", None)
        if not isinstance(reads, dict):
            reads = ui._reads = {}
        mine = reads.setdefault(step.id, {"_n": 0})
        if sig is not None and mine.get(full) == sig:
            return ("Refused to run read_file: that file is already in your context and unchanged since your last read. "
                    "Use what you have and continue with the step.")
        if mine["_n"] >= MAX_READS_PER_STEP:
            return ("Refused to run read_file: at most 2 reads per step. Work from what you already read, "
                    "or reply step_done if the step's files are written.")
        mine["_n"] += 1
        if sig is not None:
            mine[full] = sig
    return execute_tool(clean, ui)


def _owner_step(plan, rel: str, fallback):
    for s_ in plan.steps:
        if rel in [f.strip() for f in (s_.files or [])] and s_.status in ("done", "active", "failed", "pending"):
            return s_
    return fallback


def _route_fixes(ui, goal, plan, step, findings, st) -> bool:
    """Send each finding to the step that owns its file: unlock ONLY that file, regenerate it in file mode with the
    current contents + the exact diagnosis. Returns False if a file could not be produced."""
    ws = ui.current_workspace_path
    by_file = {}
    for f in findings:
        if f.sev == "error" and (Path(ws) / f.file).is_file():
            by_file.setdefault(f.file, []).append(f)
    if not isinstance(getattr(ui, "unlocked_files", None), set):
        ui.unlocked_files = set()
    if not isinstance(getattr(ui, "verified_files", None), set):
        ui.verified_files = set()
    fx = getattr(step, "_fixer", None)
    if fx is None:                                            # one fixer per verify step: budgets persist across rounds
        fx = _make_fixer(ui, step, sorted(by_file), st, lambda: [])
        step._fixer = fx
    progressed = False
    for rel, fs in list(by_file.items())[:3]:
        owner = _owner_step(plan, rel, step)
        issues = list(dict.fromkeys(x.text() for x in fs[:8]))
        ui.log_terminal(f"↳ fixing {rel} (owned by step {owner.id}):\n" + "\n".join(f"- {i}" for i in issues), tag="error")
        if rel not in fx.files:
            fx.files.append(rel)
        ui.unlocked_files.add(rel)
        ui.verified_files.discard(rel)
        saved = getattr(ui, "current_step_files", None)
        ui.current_step_files = [rel]
        try:
            changed = fx.fix_once(rel, issues)
        finally:
            ui.current_step_files = saved
        progressed = progressed or changed
        if not changed:
            ui.log_terminal(f"no further fix strategy changed {rel}", tag="error")
        ui.verified_files.add(rel)
        ui.unlocked_files.discard(rel)
    if progressed:
        step._fix_progress = True          # read by _run_verify_step_inner to tell a stuck attempt from a slow one
    return progressed


def _critique(ui, ws) -> list:
    """Screenshot critique (Vision model): full-page 375 + 1440 with the brief and playbook, scored on the rubric.
    Returns lint Findings for style.css (empty when skipped or nothing to fix)."""
    import vision
    import visual_cache
    if not vision.configured():
        if not getattr(ui, "_critique_skip_logged", False):
            ui.log_terminal("Design critique " + vision.SKIPPED + "; the code design lint ran instead.", tag="info")
            ui._critique_skip_logged = True
        return []
    if not vision.supports_images():
        if not getattr(ui, "_critique_skip_logged", False):
            ui.log_terminal("Design critique " + vision.NO_IMAGES + "; the code design lint ran instead.", tag="info")
            ui._critique_skip_logged = True
        return []
    vps = verifier.configured_viewports()
    pair = [vps[0], vps[-1]] if len(vps) > 1 else vps          # one mobile, one desktop: the critique set
    shot_pairs = verifier.capture(ws, pair)
    if not shot_pairs:
        ui.log_terminal("Design critique skipped: screenshots could not be taken", tag="error")
        return []
    cache = visual_cache.VisualCache(ws)
    prev = _shot_store(ws, shot_pairs, cache)
    states = [cache.prepare(label, png) for label, png in shot_pairs]
    if not any(s["changed"] for s in states):
        last = (states[0].get("cached_result") or {})
        ui.log_terminal("Design critique: screenshots unchanged at "
                        + ", ".join(label for label, _ in shot_pairs)
                        + " - reusing the last critique, no vision call.", tag="info")
        _record_visual(ui, ws, shot_pairs, states, prev, last, cached=True)
        return _critique_findings(last)
    payload = [s["payload"] or png for s, (_, png) in zip(states, shot_pairs)]
    mime = next((s["mime"] for s in states if s["mime"]), "image/png")
    sent = sum(len(p) for p in payload)
    raw = sum(len(png) for _, png in shot_pairs)
    ui.log_terminal(f"Design critique: sending {len(payload)} screenshot(s), "
                    f"{sent // 1024} KB (from {raw // 1024} KB) as {mime}", tag="tool")
    b = getattr(ui, "design_brief", None) or {}
    res, err = vision.critique(payload, json.dumps({k: b.get(k) for k in ("fonts", "palette", "hero", "cta", "card")}),
                               design_skill.skill_text(), mime=mime,
                               labels=[label for label, _ in shot_pairs])
    if err:
        ui.log_terminal("Design critique: " + err, tag="error")
        return []
    scores = res.get("scores") or {}
    ui.log_terminal("Design critique scores: " + ", ".join(f"{k} {v}" for k, v in scores.items()), tag="tool")
    for label, png in shot_pairs:
        cache.store(label, png, res)
    cache.save()
    _record_visual(ui, ws, shot_pairs, states, prev, res, cached=False)
    out = _critique_findings(res)
    if out:
        ui.log_terminal(f"Design critique: {len(out)} fix(es) sent to style.css", tag="tool")
    return out


def _critique_findings(res: dict) -> list:
    """Vision fixes -> lint Findings for style.css. Same shape whether the result was fresh or cached."""
    out = []
    for f in (res or {}).get("fixes") or []:
        if not (f.get("selector") and f.get("property")):
            continue
        msg = f"design critique: {f['selector']} {{ {f['property']}: {f.get('value', '')} }}  ({f.get('why', '')[:100]})"
        out.append(lint.Finding("style.css", 1, msg, code="critique"))
    return out


SHOT_DIR = "shots"


def _shot_store(ws, shot_pairs, cache) -> dict:
    """Write this round's screenshots next to the cache and keep the round before it.

    Returns {label: previous_png} for the before/after comparison; empty on the first round."""
    import visual_cache
    prev: dict = {}
    d = Path(ws) / visual_cache.STATE_DIR / SHOT_DIR
    try:
        d.mkdir(parents=True, exist_ok=True)
    except (OSError, ValueError):
        return prev
    for label, png in shot_pairs:
        now, before = d / f"{label}.png", d / f"{label}.prev.png"
        try:
            if now.is_file():
                old = now.read_bytes()
                if old != png:                      # only a real change becomes the "before" image
                    before.write_bytes(old)
                    prev[label] = old
                elif before.is_file():
                    prev[label] = before.read_bytes()
            now.write_bytes(png)
        except (OSError, ValueError):
            continue
    return prev


def _record_visual(ui, ws, shot_pairs, states, prev: dict, res: dict, cached: bool) -> None:
    """Stash this round on the UI delegate: the Visual QA view and the quality report read it from here.
    Holds paths and measurements, never image bytes."""
    import visual_cache
    shots = Path(ws) / visual_cache.STATE_DIR / SHOT_DIR
    rounds = []
    for (label, png), st in zip(shot_pairs, states):
        cmp_ = visual_cache.VisualCache(ws).compare(label, png, prev[label]) \
            if label in prev else {"diff": None, "regression": False, "measured": False, "label": label}
        rounds.append({"viewport": label, "hash": st["hash"], "changed": st["changed"],
                       "bytes": len(png), "sent_bytes": len(st["payload"] or b""),
                       "diff": cmp_["diff"], "regression": cmp_["regression"],
                       "shot": str(shots / f"{label}.png"),
                       "previous": str(shots / f"{label}.prev.png") if label in prev else ""})
    ui.visual_round = {"at": time.time(), "cached": bool(cached), "scores": (res or {}).get("scores") or {},
                       "fixes": (res or {}).get("fixes") or [], "viewports": rounds}
    hist = getattr(ui, "visual_history", None)
    if hist is None:
        hist = ui.visual_history = []
    hist.append(ui.visual_round)
    del hist[:-20]
    for r in rounds:
        if r["regression"]:
            ui.log_terminal(f"Visual change at {r['viewport']}: {r['diff'] * 100:.1f}% of the page differs "
                            "from the previous round", tag="info")


def _run_verify_step(ui, goal, goal_type, plan, step, st) -> dict:
    """Engine gate: lint, then the 4-viewport browser table. Failures are routed to the files' owners."""
    t0 = time.time()
    try:
        return _run_verify_step_inner(ui, goal, goal_type, plan, step, st)
    finally:
        ph = _eff(ui).setdefault("phase_s", {})
        ph["verify"] = round(ph.get("verify", 0) + time.time() - t0, 1)


REVIEW_FILE_CHARS = 14000


def _probe_fallback(ws: str, failures) -> list:
    """No Reviewer available: hand the measured facts straight to the Coder, routed by kind of problem."""
    files = {p.suffix.lower(): p.name for p in sorted(Path(ws).iterdir()) if p.is_file()}
    js, css, html = files.get(".js"), files.get(".css"), files.get(".html")
    out = []
    for r in failures:
        if re.search(r"columns|labelled", r.check):
            target = css if "columns" in r.check else html
        elif re.search(r"file exists", r.check):
            target = css or html
        else:
            target = js or html
        if target:
            out.append(lint.Finding(target, 1, f"[browser] {r.check}: {r.detail}", code="interact"))
    return out


def _reviewer_diagnose(ui, goal: str, ws: str, probe) -> list:
    """The Reviewer reads what the real browser measured plus the code, finds the exact cause of each failure and
    writes the change for the Coder (file, cause, change). Returns lint Findings for _route_fixes."""
    files = [p for p in sorted(Path(ws).iterdir()) if p.is_file() and p.suffix.lower() in (".html", ".css", ".js")]
    code = []
    for p in files:
        text = p.read_text(encoding="utf-8", errors="replace")
        code.append(f"=== {p.name} ({len(text)} chars) ===\n" + (text if len(text) <= REVIEW_FILE_CHARS else
                    text[:REVIEW_FILE_CHARS] + f"\n... [{len(text) - REVIEW_FILE_CHARS} more chars]"))
    fails = "\n".join(f"- {r.check}: {r.detail}" for r in probe.failures)
    prompt = ("You are the code Reviewer. A real browser just USED this page the way a visitor would (clicked the "
              "tabs, typed in the search, clicked an item, pressed Escape, toggled the theme). These checks FAILED. "
              "They are measured facts, not opinions:\n" + fails +
              "\n\nGOAL (what the page must do):\n" + (goal or "")[:1500] + "\n\n" +
              agent_tools.project_instructions(ws) +
              "\n\nCODE:\n" + "\n\n".join(code) +
              "\n\nFor EVERY failure find the exact cause in the code (name the selector, id, function or line) and "
              "write the precise change the Coder must make. Keep the existing design; change only what fixes the "
              "failure. Reply ONLY JSON:\n"
              '{"fixes": [{"file": "<index.html|style.css|script.js...>", "check": "<the failed check>", '
              '"cause": "<exact cause in that file>", "change": "<exact change: what to add/replace, with the code>"}]}'
              "\nOne entry per file change, at most 8. A failure may need changes in two files: give two entries.")
    bus.handoff("engine", "reviewer", "verify", "browser results to diagnose")
    ui.log_terminal(f"Reviewer: diagnosing {len(probe.failures)} browser failure(s)...", tag="info")
    try:
        data = call_role("reviewer", prompt, notify=ui.log_terminal, stop=lambda: ui._stop_requested, max_tokens=2500)
    except TypeError:
        data = call_role("reviewer", prompt, notify=ui.log_terminal, stop=lambda: ui._stop_requested)
    eff_count(ui, "reviewer", data)
    fixes = []
    if "error" not in data:
        try:
            got = extract_json(data.get("response") or "")
            fixes = [f for f in (got.get("fixes") or []) if isinstance(f, dict)]
        except Exception:
            fixes = []
    names = {p.name for p in files}
    out = []
    for f in fixes:
        rel = str(f.get("file") or "").strip().lstrip("./")
        rel = rel if rel in names else next((n for n in names if n.endswith(Path(rel).name)), "")
        change = str(f.get("change") or "").strip()
        if rel and change:
            out.append(lint.Finding(rel, 1, f"[Reviewer] {str(f.get('check') or 'browser check')}: "
                                            f"{str(f.get('cause') or '').strip()} FIX: {change}"[:1800],
                                    code="review-fix"))
    if out:
        bus.handoff("reviewer", "coder", "verify", f"{len(out)} exact fix(es)")
        ui.log_terminal("Reviewer → Coder:\n" + "\n".join(f"- {x.file}: {x.msg[:220]}" for x in out), tag="tool")
        return out
    ui.log_terminal("Reviewer gave no usable fixes; sending the browser measurements to the Coder directly",
                    tag="info")
    return _probe_fallback(ws, probe.failures)


def _engine_build(ui, ws) -> list:
    """Run the project's own build when it has one. [] = nothing to build, or the build passed."""
    import buildcheck
    if not buildcheck.is_framework(ws):
        return []
    import coder_assist
    if not coder_assist.node_available():
        ui.log_terminal("Engine build skipped: Node.js is not available on this machine", tag="error")
        return []
    ok, out, how = buildcheck.run(ws, log=ui.log_terminal,
                                  should_stop=lambda: bool(getattr(ui, "_stop_requested", False)))
    state = _verify_state(ui)
    if how == "stopped":
        raise RunStopped("stopped by user")
    if ok:
        state["built"] = True
        ui.log_terminal("✔ Engine build: npm run build passed", tag="info")
        return []
    state["built"] = False
    if how == "timeout":
        ui.log_terminal(f"Engine build timed out after {buildcheck.TIMEOUT}s", tag="error")
        return []
    ui.log_terminal("Engine build FAILED:\n" + buildcheck.tail(out), tag="error")
    found = buildcheck.findings(ws, out)
    if found:
        bus.guard("engine", "build_failed", found[0].file, found[0].msg[:120])
        return found
    # The compiler named no file the engine could route to: let the Reviewer read the output and say which.
    return _reviewer_on_build(ui, ws, out)


def _reviewer_on_build(ui, ws, output: str) -> list:
    """The Reviewer turns an unattributed build failure into per-file fixes for the Coder."""
    import buildcheck
    files = [p for p in sorted(Path(ws).rglob("*")) if p.is_file()
             and p.suffix.lower() in (".tsx", ".ts", ".jsx", ".js", ".css", ".html")
             and "node_modules" not in p.parts and "dist" not in p.parts][:14]
    rel_names = [p.relative_to(ws).as_posix() for p in files]
    code = []
    for p, rel in zip(files, rel_names):
        text = p.read_text(encoding="utf-8", errors="replace")
        code.append(f"=== {rel} ({len(text)} chars) ===\n" + (text if len(text) <= REVIEW_FILE_CHARS else
                    text[:REVIEW_FILE_CHARS] + f"\n... [{len(text) - REVIEW_FILE_CHARS} more chars]"))
    prompt = ("You are the code Reviewer. The project's own build just failed. This is the compiler's output - "
              "measured fact, not opinion:\n" + buildcheck.tail(output, 2500) +
              "\n\nFILES:\n" + "\n".join(f"- {n}" for n in rel_names) +
              "\n\nCODE:\n" + "\n\n".join(code) +
              "\n\nName the file that causes each error and the exact change that fixes it. Reply ONLY JSON:\n"
              '{"fixes": [{"file": "<path from the list>", "cause": "<exact cause>", '
              '"change": "<exact change, with the code>"}]}  (at most 6 entries)')
    bus.handoff("engine", "reviewer", "build", "build output to diagnose")
    ui.log_terminal("Reviewer: diagnosing the build failure...", tag="info")
    try:
        data = call_role("reviewer", prompt, notify=ui.log_terminal, stop=lambda: ui._stop_requested, max_tokens=2500)
    except TypeError:
        data = call_role("reviewer", prompt, notify=ui.log_terminal, stop=lambda: ui._stop_requested)
    eff_count(ui, "reviewer", data)
    fixes = []
    if "error" not in data:
        try:
            fixes = [f for f in (extract_json(data.get("response") or "").get("fixes") or []) if isinstance(f, dict)]
        except Exception:
            fixes = []
    out_f = []
    for f in fixes:
        rel = str(f.get("file") or "").strip().lstrip("./").replace("\\", "/")
        rel = rel if rel in rel_names else next((n for n in rel_names if n.endswith(Path(rel).name)), "")
        change = str(f.get("change") or "").strip()
        if rel and change:
            out_f.append(lint.Finding(rel, 1, f"[build] {str(f.get('cause') or '').strip()} "
                                              f"FIX: {change}"[:1800], code="build"))
    if out_f:
        bus.handoff("reviewer", "coder", "build", f"{len(out_f)} exact fix(es)")
        ui.log_terminal("Reviewer → Coder:\n" + "\n".join(f"- {x.file}: {x.msg[:220]}" for x in out_f), tag="tool")
    else:
        ui.log_terminal("Reviewer could not attribute the build failure to a file", tag="error")
    return out_f


def _quality_report(ui, ws, rep=None, findings=None, build_result=None) -> dict:
    """Score this run from the evidence just collected, print it and write .tandem/quality.json.

    Nothing here measures anything itself: a category with no evidence is reported as not measured."""
    import quality
    import vision
    skipped = ""
    if not vision.configured():
        skipped = vision.SKIPPED
    elif not vision.supports_images():
        skipped = vision.NO_IMAGES
    vr = getattr(ui, "visual_round", None) or {}
    rep_d = quality.build(verify=rep, findings=findings, build_result=build_result,
                          images=getattr(ui, "image_result", None),
                          critique={"scores": vr.get("scores") or {}, "fixes": vr.get("fixes") or []} if vr else None,
                          visual=vr, vision_skipped=skipped)
    ui.quality_report = rep_d
    ui.log_terminal(quality.table(rep_d), tag="info")
    quality.save(ws, rep_d)
    return rep_d


def _run_verify_step_inner(ui, goal, goal_type, plan, step, st) -> dict:
    ws = ui.current_workspace_path
    last = ""
    # Every ATTEMPT of this step starts with a fresh fix budget. The fixer used to live on the step object, so
    # when the Planner sent the run back here its Coder and Reviewer budgets were already spent: the attempt
    # paid for a full browser pass at four viewports and then printed "no further fix strategy changed
    # style.css" without calling anything. Two such attempts in a row that end on the same failures are the
    # signal to stop, and _verify_sig carries that across attempts.
    prev_sig, step._fixer, step._fix_progress = getattr(step, "_verify_sig", None), None, False
    rep, findings = None, []
    visual = bool((getattr(ui, "design_ctx", None) or {}).get("visual")) or _is_visual(goal_type, goal)
    tier = _settings.get().tier
    critique_rounds = int(((_settings.get().data.get("images") or {}).get("critique_rounds", 2)) or 0)
    critiqued = 0
    for rnd in range(MAX_VERIFY_FIX_ROUNDS + critique_rounds + 1):
        if ui._stop_requested:
            raise RunStopped("stopped by user")
        # A framework project is gated on its own compiler first: nothing can be verified in a browser
        # until the bundler accepts the code (and the Coder never has to run the build itself).
        findings = _engine_build(ui, ws) or [f for f in lint.lint_project(ws, final=True) if f.sev == "error"]
        if findings:
            last = lint.format_findings(findings)
            ui.log_terminal(last, tag="error")
        else:
            vps = verifier.configured_viewports()
            ui.log_terminal("Engine verification at "
                            + " / ".join(verifier.label_of(w, h) for w, h in vps)
                            + (" + design lint" if visual else "") + " ...")
            rep = verifier.verify(ws, goal, viewports=vps, log=ui.log_terminal, design=visual,
                                  image_needs=getattr(ui, "image_needs", None), tier=tier)
            ui.log_terminal(rep.table(), tag="info" if rep.passed else "error")
            if rep.error:
                return {"ok": False, "reason": rep.error, "tail": [], "written": [], "milestone": "", "no_retry": True}
            if rep.passed:
                # USE the page (tabs, search, modal, theme) - the Reviewer turns failures into exact Coder fixes
                import interact
                probe = interact.run(ws, goal, log=ui.log_terminal)
                if probe.error:
                    ui.log_terminal(f"Interaction checks skipped: {probe.error}", tag="info")
                elif probe.results:
                    ui.log_terminal(probe.table(), tag="info" if probe.passed else "error")
                if not probe.error and probe.failures:
                    last = probe.table()
                    if rnd >= MAX_VERIFY_FIX_ROUNDS:
                        break
                    fixes = _reviewer_diagnose(ui, goal, ws, probe)
                    if fixes and _route_fixes(ui, goal, plan, step, fixes, st):
                        continue                     # re-verify (layout + interaction) after the fixes
                    break
                crit = _critique(ui, ws) if (visual and critiqued < critique_rounds) else []
                if crit:
                    critiqued += 1
                    if _route_fixes(ui, goal, plan, step, crit, st):
                        continue                     # re-verify after the critique fixes
                state = _verify_state(ui)
                state["ok"], state["errors"] = True, []
                _quality_report(ui, ws, rep, findings)
                ui.log_terminal("✔ VERIFIED: the full table passed"
                                + (f" ({len(rep.warnings())} design warning(s), Simple tier)" if rep.warnings() else ""))
                return {"ok": True, "message": "engine verification passed (all viewports)", "tail": [],
                        "written": [], "milestone": "browser check passed"}
            findings = list(rep.findings)
            seen = {(f.file, f.msg) for f in findings}
            for r in rep.failures():
                if (r.file, r.check) not in seen and r.file and (Path(ws) / r.file).is_file():
                    findings.append(lint.Finding(r.file, r.line or 1, f"{r.check} failed at {r.viewport}px: {r.detail}",
                                                 code="verify"))
            last = rep.table()
        if rnd >= MAX_VERIFY_FIX_ROUNDS:
            break
        if not _route_fixes(ui, goal, plan, step, findings, st):
            break
    state = _verify_state(ui)
    state["ok"], state["errors"] = False, [last[:300]]
    _quality_report(ui, ws, rep, findings)
    sig, step._verify_sig = last[:1500], last[:1500]
    stuck = ""
    if prev_sig is not None and sig == prev_sig and not getattr(step, "_fix_progress", False):
        stuck = ("\n\nNo fix strategy changed any file in this attempt and the checks that fail are exactly the "
                 "ones that failed last time. Running this step again unchanged cannot help: change the plan "
                 "instead (a step that REWRITES the file in question), or accept these checks as unmet.")
        ui.log_terminal("Two attempts in a row ended on the same failures with nothing changed; telling the "
                        "Planner that re-running this step cannot help", tag="error")
    return {"ok": False, "reason": "engine verification failed:\n" + last[:1500] + stuck, "tail": [], "written": [],
            "milestone": "", "no_retry": True}


def eff_count(ui, role: str, data: dict) -> None:
    """Efficiency counters: calls and tokens per role (see _eff_report)."""
    e = _eff(ui)
    e[f"calls.{role}"] = e.get(f"calls.{role}", 0) + 1
    if isinstance(data, dict) and "error" not in data:
        e[f"tokens_in.{role}"] = e.get(f"tokens_in.{role}", 0) + int(data.get("prompt_eval_count") or 0)
        e[f"tokens_out.{role}"] = e.get(f"tokens_out.{role}", 0) + int(data.get("eval_count") or 0)


def _call_coder(ui, prompt_text: str, messages, temperature=None, role: str = "coder", max_tokens=None) -> dict:
    """One model call. Tolerates call_role stand-ins that lack the newer keyword arguments."""
    kw = {}
    if messages:
        kw["messages"] = messages
    if temperature is not None:
        kw["temperature"] = temperature
    if max_tokens:
        kw["max_tokens"] = max_tokens
    base = dict(notify=ui.log_terminal, stop=lambda: ui._stop_requested)
    while True:
        try:
            data = call_role(role, prompt_text, **base, **kw)
            eff_count(ui, role, data)
            return data
        except TypeError:
            if "max_tokens" in kw:
                kw.pop("max_tokens")
            elif "temperature" in kw:
                kw.pop("temperature")
            elif "messages" in kw:
                kw.pop("messages")
            else:
                raise


def _quality_for(goal: str, rel: str) -> str:
    ext = Path(rel).suffix.lower()
    if ext not in (".html", ".htm", ".css", ".js", ".mjs"):
        return ""
    plain = coder_assist.is_plain_web(goal)
    bar = coder_assist.QUALITY_BAR_PLAIN if plain else coder_assist.QUALITY_BAR
    if ext == ".css" and re.search(r"\bwarm\b", goal or "", re.IGNORECASE):
        bar += "\n" + coder_assist.WARM_LINE
    if plain and motion_web.enabled():                   # vanilla builds get Motion One, not a framework
        block = motion_web.coder_block(rel)
        if block:
            bar += "\n\n" + block
    return bar


def _write_through_tools(ui, rel: str, content: str, append: bool) -> str:
    ws = ui.current_workspace_path
    if append:
        try:
            cur = Path(os.path.join(ws, rel)).read_text(encoding="utf-8")
        except OSError:
            cur = ""
        merged = file_mode.merge_append(rel, cur, content)
        if merged == cur:
            ui.log_terminal(f"Append to {rel}: the new code was already in the file; nothing added", tag="info")
        content = merged
    if rel.lower().endswith(autofix.MODULE_EXT):
        content, n_dropped = autofix.dedupe_default_export(content)
        if n_dropped:                 # two `export default` in one module = the bundler refuses to build at all
            ui.log_terminal(f"Engine fix: dropped {n_dropped} superseded `export default` in {rel}", tag="tool")
            bus.guard("coder", "engine_fix", rel, f"dropped {n_dropped} superseded export default")
    if rel.lower().endswith((".css", ".scss")):
        content, n_merged = autofix.dedupe_css(content)      # the engine merges repeats; the model never could
        if n_merged:
            ui.log_terminal(f"Engine fix: merged {n_merged} duplicate rule(s) in {rel}", tag="tool")
            bus.guard("coder", "engine_fix", rel, f"merged {n_merged} duplicate rule(s)")
    if rel.lower().endswith(".css") and getattr(ui, "design_brief", None):
        content = design_brief.apply_tokens(content, ui.design_brief, getattr(ui, "image_result", None))
    j = json.dumps({"tool": "write_file", "path": rel, "content": content}, ensure_ascii=False)
    result = execute_tool(j, ui)
    if result.startswith("Written ->"):
        wpf = _eff(ui).setdefault("writes_per_file", {})
        wpf[rel] = wpf.get(rel, 0) + 1
        if rel.lower().endswith((".js", ".css", ".html", ".htm")) and "/" not in rel.replace("\\", "/"):
            try:                                   # a static page must load its own scripts and styles (engine,
                notes = list(autofix.wire_scripts(ws))      # not the model)
                notes += list(autofix.wire_styles(ws))
                if motion_web.enabled():
                    notes += motion_web.wire(ws)
                for note in notes:
                    ui.log_terminal("Engine fix: " + note, tag="tool")
                    bus.guard("coder", "engine_fix", "index.html", note)
            except Exception as e:                 # never let a convenience fix break a write
                ui.log_terminal(f"script wiring skipped: {e}", tag="info")
    _record_write(ui, j, result)
    ui.log_ai_result(result.startswith("Written ->"), result)
    return result


def _brain_write(ui, goal, step, rel, user_prompt: str, append: bool):
    """The cloud Brain writes the file itself (logged with its token cost)."""
    prompt = (file_mode.SYSTEM_RULES + "\n\nYou are the cloud model: the local model could not produce this file.\n\n"
              + user_prompt)
    data = _call_coder(ui, prompt, None, None, role="planner")
    if "error" in data:
        return "", f"the Brain call failed: {data['error']}"
    cost = int(data.get("eval_count") or 0) + int(data.get("prompt_eval_count") or 0)
    ui.planner_calls = getattr(ui, "planner_calls", 0) + 1
    ui._increment_tokens(int(data.get("eval_count") or 0))
    ui.log_terminal(f"▲ Brain fallback wrote {rel} ({cost:,} tokens)", tag="error")
    bus.guard("coder", "brain_fallback", rel, f"{cost:,} tokens")
    content, how = file_mode.salvage(data.get("response") or "", rel)
    bus.parse("planner", how or "unparseable", "file", how, rel, data.get("response") or "", "brain fallback")
    return content, ("" if content else "the Brain's reply had no usable code")


def _produce_file(ui, goal, step, rel: str, st, correction: str = "", current: str = None) -> tuple:
    """Get ONE valid file written: fresh single-turn prompts, a temperature ladder, then the Brain.
    Returns (ok, note). Format problems are handled here and never reach the Planner."""
    ws = ui.current_workspace_path
    fix_round = bool(correction)
    if current is None and Path(os.path.join(ws, rel)).is_file():
        try:
            current = Path(os.path.join(ws, rel)).read_text(encoding="utf-8")
        except OSError:
            current = None
    # An append step asks only for the NEW code. A fix round rewrites the whole file, but only when the model can
    # see (and reproduce) all of it; a bigger file is fixed by appending corrected rules.
    if fix_round:      # a module is always rewritten whole: appended rules would duplicate its default export
        append = (len(current or "") > file_mode.FIX_FULL_LIMIT
                  and Path(rel).suffix.lower() in file_mode.APPENDABLE_EXT)
    else:
        append = file_mode.is_append_step(ws, step, rel)
    ctx = file_mode.build_context(ws, rel, step, current if (append or fix_round) else None, tail=append)
    quality = _quality_for(goal, rel)
    rules = agent_tools.project_instructions(ws)
    if rules:
        quality = (rules + quality).strip()
    if getattr(ui, "design_brief", None):
        ir = getattr(ui, "image_result", None) or {}
        if ir.get("images"):
            quality = re.sub(r"Image placeholders:[^\n]*\n?", "Images: use ONLY the IMAGES listed below (real "
                             "photos, local paths). NEVER base64 or data: URIs.\n", quality)
        extra = design_brief.coder_block(ui.design_brief, ir, rel, getattr(ui, "site_content", None),
                                         getattr(ui, "image_needs", None))
        if extra:
            quality = (quality + "\n\n" + extra).strip()
    hand = handoff.coder_block(rel, getattr(ui, "file_map", None) or [], getattr(ui, "ui_brief", None))
    if hand:
        quality = (quality + "\n\n" + hand).strip()
    kind, detail, last_prompt = "", "", ""
    for attempt in range(file_mode.MAX_TRIES):
        if ui._stop_requested:
            raise RunStopped("stopped by user")
        enforce_limits(ui, st, only=("max_runtime_min",))
        temp = min(file_mode.TEMP_MAX, file_mode.TEMP_BASE + file_mode.TEMP_STEP * attempt)
        corr = correction if attempt == 0 else (file_mode.correction_line(rel, kind, detail, append) if kind else correction)
        if kind == "edit":
            corr = (f"Your last reply was <<<EDIT/<<<SEARCH edit blocks ({detail}). Do NOT send edit blocks: reply "
                    f"with the COMPLETE contents of {rel}." + (f" {correction}" if correction else ""))
        user = file_mode.build_prompt(goal, step, rel, ctx, quality, corr, append)
        system = file_mode.SYSTEM_RULES
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        ui.log_terminal(f"\n--- {step.id}: {step.title}  [file mode: {rel}]"
                        + (f"  (retry {attempt}, temp {temp:.2f})" if attempt else "") + " ---")
        data = _call_coder(ui, f"[system] {system}\n\n[user] {user}", messages, temp, max_tokens=FILE_MAX_TOKENS)
        if "error" in data:
            ui.show_llm_error(data)
            return False, f"coder LLM error: {data['error']}"
        st.tool_calls += 1
        ui._increment_tokens(data.get("eval_count", 0) or 0)
        response = (data.get("response") or "").strip()
        # A long file cut off by the output limit is CONTINUED, not discarded (a looping reply is not: it is retried)
        conts = 0
        reasoning_only = file_mode.is_reasoning_only(response)
        def cut_off(d, txt):
            """The server said it hit the output limit - or it said nothing at all and the reply is visibly cut
            off mid-file. Any other reason it gives (stop, degenerate) is trusted as it stands."""
            reason = d.get("done_reason") or ""
            return reason == "length" or (not reason and file_mode.looks_truncated(txt))
        while cut_off(data, response) and response and conts < MAX_CONTINUATIONS \
                and not file_mode.is_degenerate(response) and not reasoning_only:
            conts += 1
            so_far = file_mode.partial_code(response)
            ui.log_terminal(f"Reply hit the output limit after {len(so_far)} chars: asking the model to continue "
                            f"({conts}/{MAX_CONTINUATIONS})", tag="error")
            bus.guard("coder", "truncated", rel, f"output limit hit; continuation {conts}")
            msgs2 = messages + [{"role": "assistant", "content": "```\n" + so_far},
                                {"role": "user", "content": file_mode.continue_line(rel)}]
            data = _call_coder(ui, f"[continue] {rel}", msgs2, temp, max_tokens=FILE_MAX_TOKENS)
            if "error" in data:
                break
            st.tool_calls += 1
            ui._increment_tokens(data.get("eval_count", 0) or 0)
            response = "```\n" + file_mode.join_continuation(so_far, data.get("response") or "") + "```"
            if data.get("done_reason") == "length":
                data["done_reason"] = "length"
            else:
                data["done_reason"] = "stop"
        ui.log_terminal("Raw response:\n" + (response if len(response) <= 400 else response[:400] + " ...[truncated]"), tag="agent")
        retry_txt = "" if attempt == 0 else f"fresh, temp {temp:.2f}"
        if data.get("done_reason") == "degenerate":
            content, how = "", "degenerate"
        elif reasoning_only:                              # thought aloud and ran out of budget before any code
            content, how = "", "reasoning"
        elif data.get("done_reason") == "length":
            content, how = "", "truncated"
        else:
            content, how = file_mode.salvage(response, rel)
        if how == "edit":                                 # SEARCH/REPLACE blocks instead of the file: apply them
            import fixer
            new, n, total = fixer.apply_edit_reply(current or "", response, rel) if current else ("", 0, 0)
            bus.parse("coder", "edit", "file", f"{n}/{total} blocks applied", rel, response, retry_txt)
            if n:
                ui.log_terminal(f"Applied {n}/{total} edit block(s) to {rel}")
                ui._engine_edit = True
                try:
                    result = _write_through_tools(ui, rel, new, False)
                finally:
                    ui._engine_edit = False
                if result.startswith("Written ->"):
                    return True, ""
                kind, detail = "refused", result.replace("Refused to run write_file: ", "")
            else:
                why = ("its SEARCH text matched nothing in the file" if total else
                       "the file does not exist yet" if not current else "no readable SEARCH/=== block")
                ui.log_terminal(f"⛔ The Coder sent edit blocks for {rel} but {why}; retrying for the full file",
                                tag="error")
                kind, detail = "edit", why
            ui.log_ai_result(False, detail)
            continue
        ui.log_ai_step(st.tool_calls, 0, json.dumps({"tool": "write_file", "path": rel, "content": content[:2000]}),
                       "", attempt + 1)
        if not content:
            degenerate = file_mode.is_degenerate(response) or how == "degenerate"
            if file_mode.is_reasoning_only(response):
                ui.log_terminal("The model reasoned aloud and produced no code (thinking is off for the coder; "
                                "retrying with a plain instruction)", tag="error")
            outcome = "degenerate" if degenerate else ("truncated" if how == "truncated" else "unparseable")
            if how == "reasoning":
                degenerate, outcome = False, "unparseable"
            bus.parse("coder", outcome, "file", "", rel, response, retry_txt)
            kind = ("degenerate" if how == "degenerate" else "empty" if degenerate or not response
                    else ("truncated" if how == "truncated" else "unparseable"))
            detail = ""
            ui.log_terminal(f"⛔ reply not usable ({outcome}); fresh retry", tag="error")
            ui.log_ai_result(False, f"{outcome}: no usable file content")
            continue
        talking = coder_assist.commentary_reason(content) if attempt + 1 < file_mode.MAX_TRIES else ""
        if talking:          # the file argues with itself: what ships is half of each approach, so retry fresh
            bus.parse("coder", "commentary", "file", "", rel, response, retry_txt)
            ui.log_terminal(f"⛔ {rel}: the reply reasons inside the file ("
                            + talking.split(":", 1)[1].split(". ")[0].strip() + "); fresh retry", tag="error")
            ui.log_ai_result(False, "thinking-aloud comments in the file")
            kind, detail = "commentary", talking
            continue
        bus.parse("coder", {"block": "block", "json": "json", "fence": "fence", "inline": "inline", "raw": "raw"}.get(how, how),
                  "file", how, rel, response, retry_txt)
        ui.log_terminal(f"Parsed {rel} from a {how} reply ({len(content)} chars)")
        result = _write_through_tools(ui, rel, content, append)
        if result.startswith("Written ->"):
            return True, ""
        if "shorter than the verified version" in result and rel.endswith(".css") and current and not append:
            merged = file_mode.merge_css(current, content)       # the reply held only the new rules: keep them
            if merged != current:
                ui.log_terminal(f"Merged the new rules of the reply into {rel} (it was not a full rewrite)")
                result = _write_through_tools(ui, rel, merged, False)
                if result.startswith("Written ->"):
                    return True, ""
        kind, detail = "refused", result.replace("Refused to run write_file: ", "")
    # ladder exhausted: the cloud Brain writes it (small files)
    last_user = file_mode.build_prompt(goal, step, rel, ctx, quality, "", append)
    content, why = _brain_write(ui, goal, step, rel, last_user, append)
    if content:
        result = _write_through_tools(ui, rel, content, append)
        if result.startswith("Written ->"):
            return True, ""
        why = result[:200]
    return False, f"could not produce {rel}: {why or detail or kind}"


REVIEW_MAX_CHARS = 24000


def _read_text(ws, rel: str) -> str:
    try:
        return Path(os.path.join(ws, rel)).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _review_checks(ui, step, fails, targets, ws) -> dict:
    """Reviewer stage: is the written file actually fine, or are the automatic checks wrong / what must change?"""
    def shown(t):
        text = _read_text(ws, t)
        if len(text) <= REVIEW_MAX_CHARS:
            return f"FILE {t} (complete, {len(text)} chars):\n{text}"
        return (f"FILE {t} (first {REVIEW_MAX_CHARS} of {len(text)} chars shown; the rest exists on disk, "
                f"it is NOT truncated):\n{text[:REVIEW_MAX_CHARS]}")
    body = "\n\n".join(shown(t) for t in targets)
    prompt = (f"You are the code Reviewer. STEP: {step.title}\n{step.instruction}\n\nAUTOMATIC CHECKS FAILED:\n"
              + "\n".join(f"- {f}" for f in fails) + f"\n\n{body}\n\n"
              'Decide if the file satisfies the step despite these checks (they can be false alarms). Reply ONLY JSON: '
              '{"accept": true|false, "reason": "...", "fixes": ["specific change", ...]}')
    ui.log_terminal("Reviewer is checking the written code...")
    data = call_role("reviewer", prompt, notify=ui.log_terminal, stop=lambda: ui._stop_requested)
    if "error" in data:
        return {}
    m = re.search(r"\{.*\}", data.get("response") or "", re.DOTALL)
    try:
        v = json.loads(m.group(0)) if m else {}
    except ValueError:
        v = {}
    return v if isinstance(v, dict) else {}


def _eff(ui) -> dict:
    """Per-run efficiency counters (shown and saved at the end of the run)."""
    if not isinstance(getattr(ui, "eff", None), dict):
        ui.eff = {}
    return ui.eff


def _make_fixer(ui, step, files, st, check):
    import fixer
    ws = ui.current_workspace_path

    def write(rel, text, engine_edit=False):
        ui._engine_edit = engine_edit
        if not isinstance(getattr(ui, "unlocked_files", None), set):
            ui.unlocked_files = set()
        was_unlocked = rel in ui.unlocked_files
        ui.unlocked_files.add(rel)                 # the engine routed this fix here: allow it for this write only
        try:
            return _write_through_tools(ui, rel, text, False).startswith("Written ->")
        finally:
            ui._engine_edit = False
            if not was_unlocked:
                ui.unlocked_files.discard(rel)

    def coder(msgs, max_tokens):
        st.tool_calls += 1
        return _call_coder(ui, "[fix] " + msgs[-1]["content"][:200], msgs, 0.15, max_tokens=max_tokens)

    def reviewer(prompt):
        try:
            return call_role("reviewer", prompt, notify=ui.log_terminal, stop=lambda: ui._stop_requested,
                             max_tokens=800)
        except TypeError:                         # stand-ins without max_tokens
            return call_role("reviewer", prompt, notify=ui.log_terminal, stop=lambda: ui._stop_requested)
    guidance = ("Never change the :root block of a .css file: the engine owns the design tokens."
                if getattr(ui, "design_brief", None) else "")
    return fixer.Fixer(ws, files, check, write, coder, reviewer, lambda m: ui.log_terminal(m, tag="tool"),
                       _eff(ui), guidance)


def _run_file_mode(ui, goal, goal_type, plan, step, st, todo) -> dict:
    """Engine-driven step: produce each missing file, then run the acceptance checks in code."""
    ws = ui.current_workspace_path
    written = []
    for rel in todo:
        while True:
            ok, note = _produce_file(ui, goal, step, rel, st)
            if ok:
                break
            choice = ui.ask_user(f"The model could not produce {rel}",
                                 f"{note}\n\nNothing was changed. Try again, or stop the run.", ["Try again", "Stop"])
            if choice != "Try again":
                raise RunStopped(f"could not produce {rel}")
        written.append(os.path.basename(rel))
    plan_ = getattr(ui, "plan", None)
    okc, fails, files = step_check.check_step(ws, step, goal, plan=plan_)
    if not okc:
        ui.log_terminal(step_check.format_failures(fails), tag="error")
        code_files = sorted(p.name for p in Path(ws).iterdir()
                            if p.is_file() and p.suffix.lower() in (".html", ".htm", ".css", ".js", ".mjs"))
        fix_files = list(dict.fromkeys(list(files) + code_files))     # a fix may belong in another file
        fx = _make_fixer(ui, step, fix_files, st, lambda: step_check.check_step(ws, step, goal, plan=plan_)[1])
        okc, fails = fx.run(fails)
        files = step_check.check_step(ws, step, goal, plan=plan_)[2] if okc else files
    if okc:
        if not isinstance(getattr(ui, "verified_files", None), set):
            ui.verified_files = set()
        ui.verified_files.update(files)
        ui.log_terminal(f"✔ Step {step.id} verified by the engine ({', '.join(files)})")
        return {"ok": True, "message": "verified by the engine: " + ", ".join(files), "tail": [], "written": written,
                "milestone": ""}
    # a VALID file was written but fails its acceptance check: that is a real failure for the Planner
    return {"ok": False, "reason": "acceptance check failed after a valid write: " + "; ".join(fails), "tail": [],
            "written": written, "milestone": ""}


def _escalate_write(ui, goal, step, path: str, fails, n: int) -> dict:
    """The local coder could not get `path` right: the Brain (cloud) writes it, if it is small."""
    ws = ui.current_workspace_path
    cur = ""
    try:
        cur = Path(os.path.join(ws, path)).read_text(encoding="utf-8")[:6000]
    except OSError:
        pass
    msg = f"{path}: {n} writes, still failing: " + "; ".join(fails)[:300]
    ui.log_terminal(f"▲ Escalating {path} to the Brain: {msg}", tag="error")
    bus.escalation("coder", "planner", msg)
    bus.guard("coder", "escalated", path, msg)
    prompt = (f"The local coding model could not produce {path} correctly after {n} tries.\n"
              f"STEP: {step.title}\n{step.instruction}\nACCEPTANCE: {step.acceptance_check}\n\n"
              "FAILED CHECKS:\n" + "\n".join(f"- {f}" for f in fails) + f"\n\nCURRENT {path}:\n{cur}\n\n"
              "Write the COMPLETE corrected file (all content, no placeholders). Reply with ONLY:\n"
              f'<<<TOOL write_file path="{path}">>>\n...file...\n<<<END>>>')
    data = call_role("planner", prompt, notify=ui.log_terminal, stop=lambda: ui._stop_requested)
    if "error" in data:
        return {"ok": False, "reason": f"escalation failed: {data['error']}"}
    ui.planner_calls = getattr(ui, "planner_calls", 0) + 1
    pr = reply_parse.parse_reply(data.get("response") or "")
    if not pr.tool_json or pr.tool != "write_file":
        return {"ok": False, "reason": f"the Brain did not return a file for {path}; failed checks: " + "; ".join(fails)}
    res = execute_tool(pr.tool_json, ui)
    if not res.startswith("Written ->"):
        return {"ok": False, "reason": f"the Brain's version of {path} was refused: {res[:300]}"}
    ok, fails2, files = step_check.check_step(ws, step, goal, plan=getattr(ui, "plan", None))
    if ok:
        ui.verified_files.update(files)
        return {"ok": True, "message": f"{path} written by the Brain and verified by the engine"}
    return {"ok": False, "reason": "still failing after the Brain's rewrite: " + "; ".join(fails2)}


def _run_attempt(ui, goal, goal_type, plan, step, context_hints, st, coding_model,
                 failure_note: str) -> dict:
    """One attempt at a step: the coder drives the tools until the ENGINE verifies the step (or the coder
    calls step_done), the attempt fails, or the user stops. Returns a result dict (see _run_step)."""
    compact_mode = coder_assist.compact_enabled(llm)
    current_input = (f"Current step: {step.title}\n{step.instruction}"
                     + (f"\n\nA PREVIOUS ATTEMPT FAILED:\n{failure_note}\nTry a different approach."
                        if failure_note and not compact_mode else ""))
    protocol_failures = step_failures = free_retries = calls = 0
    attempt_no = 1
    results, written, milestone = [], [], ""
    verified_before = bool((_verify_state(ui) or {}).get("ok"))
    if not hasattr(ui, "chat_history"):
        ui.chat_history = []
    if not isinstance(getattr(ui, "verified_files", None), set):
        ui.verified_files = set()
    if not isinstance(getattr(ui, "_step_writes", None), dict):
        ui._step_writes = {}
    ws = ui.current_workspace_path
    # A verify step is the ENGINE's: it builds the project and drives the browser itself. A framework
    # project always qualifies, whatever the goal type - otherwise the step fell to the Coder, which
    # "verified" by writing more code and never ran the build at all.
    if is_verify_step(step):
        import buildcheck
        if requires_verification(goal_type) or buildcheck.is_framework(ws):
            return _run_verify_step(ui, goal, goal_type, plan, step, st)
    if getattr(ui, "file_mode_enabled", True) and file_mode.is_file_step(step):
        # every file of this step is a text file: stay in file mode even when the files already exist (a retry),
        # so a retry runs the checks and the Reviewer, never the free-form tool loop that rewrites whole files
        return _run_file_mode(ui, goal, goal_type, plan, step, st, file_mode.applicable(ws, step))

    while True:
        if ui._stop_requested:
            raise RunStopped("stopped by user")
        enforce_limits(ui, st, only=("max_runtime_min",))
        if calls >= STEP_TOOL_CALL_CAP:
            return {"ok": False, "reason": f"{STEP_TOOL_CALL_CAP} tool calls without finishing the step",
                    "tail": results, "written": written, "milestone": milestone}

        ui.log_terminal(f"\n--- {step.id}: {step.title}"
                        + (f"  (retry {attempt_no})" if attempt_no > 1 else "") + " ---")
        compact = coder_assist.compact_enabled(llm)
        messages = None
        if compact:
            state = _verify_state(ui)
            vb = ""
            if requires_verification(goal_type):
                if state.get("ok"):
                    vb = "VERIFICATION: last browser check PASSED."
                elif state.get("errors"):
                    vb = "VERIFICATION: last browser check FAILED:\n" + "\n".join(
                        f"  - {e}" for e in state["errors"][:6]) + "\nFix these before step_done."
            system = coder_assist.build_compact_prompt(
                ui, goal_type, goal, plan, step, live_hints(ui, context_hints), vb,
                coder_assist.compact_tools_block(ui))
            messages = [{"role": "system", "content": system.strip()}]
            for a_txt, u_txt in ui.chat_history[-COMPACT_CHAT_TURNS:]:
                messages += [{"role": "assistant", "content": a_txt}, {"role": "user", "content": u_txt}]
            messages.append({"role": "user", "content": _cap_input(current_input) + "\n\n" + coder_assist.COMPACT_REMINDER})
            while sum(len(m["content"]) for m in messages) > MAX_PROMPT_CHARS and len(messages) > 3:
                del messages[1:3]                              # drop the oldest history pair, never the system prompt
            full_prompt = "\n\n".join(f"[{m['role']}] {m['content']}" for m in messages)
        else:
            full_prompt = build_system_prompt(ui, goal_type, goal, plan,
                                              live_hints(ui, context_hints), step) + "\n\n"
            for turn in ui.session_history[-MAX_HISTORY_TURNS:]:
                full_prompt += _shrink(turn) + "\n"
            full_prompt += (f"User/System Output: {_cap_input(current_input)}\n\n"
                            f"{tool_reminder(ui)}\nAgent Choice:")

        data = _call_coder(ui, full_prompt, messages, 0.15 + getattr(ui, "_temp_bump", 0.0) if compact else None)
        if "error" in data:
            ui.show_llm_error(data)
            return {"ok": False, "reason": f"coder LLM error: {data['error']}",
                    "tail": results, "written": written, "milestone": milestone}
        ui._increment_tokens(data.get("eval_count", 0) or 0)
        response = (data.get("response") or "").strip()
        done_reason = str(data.get("done_reason") or "")

        echo = response if len(response) <= 400 else response[:400] + " ...[truncated]"
        ui.log_terminal(f"Raw response:\n{echo}", tag="agent")
        pr = reply_parse.parse_reply(response)
        if pr.truncated and pr.kind == "json" and "write_file" in response:   # unescaped quotes: salvage valid code
            pm = re.search(r'"path"\s*:\s*"([^"]+)"', response)
            body, how = file_mode.lenient_json_write(response, pm.group(1) if pm else "x.txt")
            if body and pm:
                pr = reply_parse.Parsed(tool_json=json.dumps({"tool": "write_file", "path": pm.group(1), "content": body}),
                                        tool="write_file", kind="json")
                bus.parse("coder", "json-lenient", "tools", how, pm.group(1), response, "")
        clean = pr.tool_json
        if done_reason == "length":                       # the model ran out of output tokens
            pr.truncated, pr.note, clean = True, TRUNCATED_LENGTH_MSG, ""
        st.tool_calls += 1
        calls += 1
        ui.log_ai_step(st.tool_calls, 0, clean or response[:200], "", attempt_no)
        bad = coder_assist.bad_reply_reason(response) if not pr.truncated else ""
        tdata, tname, bad_note = {}, "", ""
        if not response:
            result = "Empty response from the model - no tool call to run."
            bad_note = result
            bus.guard("coder", "empty", "", "the model returned nothing")
        elif pr.truncated:
            result = "JSON parse error: " + (pr.note or "Your reply was cut off. Resend the complete file.")
            bad_note = result
            bus.guard("coder", "truncated", "", result[:200])
        elif bad:
            result = f"JSON parse error: {bad}"
            bad_note = result
            bus.guard("coder", "truncated", "", bad[:200])
        elif not clean:
            result = "Empty response from the model - no tool call to run."
            bad_note = result + " Reply with ONE tool call."
        else:
            tdata = parse_tool_call(clean) or {}
            tname = str(tdata.get("tool") or "?")
            wpath = str(tdata.get("path") or "") if tname == "write_file" else ""
            targs = {k: (v if len(str(v)) <= 160 else str(v)[:160] + "...")
                     for k, v in tdata.items() if k != "tool"}
            bus.tool_start("coder", tname, targs, raw=clean[:600])
            t_tool = time.time()
            result = _guarded_execute(ui, step, tname, tdata, clean)
            if result.startswith(coder_assist.NODE_MISSING_PREFIX):
                result = _resolve_node_missing(ui, clean, result)
            if pr.multi:
                result += "\nNOTE: one tool per reply. Only the first tool call was executed."
            bus.tool_call("coder", tname, targs, result, (time.time() - t_tool) * 1000,
                          not _step_failed(clean, result), raw=clean[:600])
        if bad_note:
            ui.log_terminal(result, tag="error")
        ok = not _step_failed(clean, result) and not bad_note
        ui.log_ai_result(ok, result)

        if tname and tname != "write_file" and not bad_note:    # failed / empty / write records never enter the chat
            ui.chat_history.append((json.dumps({k: v for k, v in tdata.items() if k != "content"})[:300], result[:300]))
        ui.chat_history[:] = ui.chat_history[-COMPACT_CHAT_TURNS * 2:]
        turn_a = _history_record(tname, tdata, result) if tname else "Agent: (no usable tool call)"
        turn_s = f"System Output: {result[:300]}"
        ui.session_history.extend([turn_a, turn_s])
        ui.current_turns.extend([turn_a, turn_s])

        if result == "STEP_DONE":
            msg = (tdata or {}).get("message", "")
            return {"ok": True, "message": msg, "tail": results, "written": written, "milestone": milestone}

        current_input = result
        _record_write(ui, clean, result)
        auto_done = None
        if result.startswith("Written ->"):
            wp = (tdata or {}).get("path") or ""
            if wp and os.path.basename(wp) not in written:
                written.append(os.path.basename(wp))
            # ── engine-side acceptance check: runs in code after EVERY write ─────────────────
            absp = wp if os.path.isabs(wp) else os.path.join(ws, wp)
            rel = os.path.relpath(os.path.abspath(absp), os.path.abspath(ws)).replace(os.sep, "/") if wp else ""
            ui._step_writes[rel] = ui._step_writes.get(rel, 0) + 1
            okc, fails, files = step_check.check_step(ws, step, goal, plan=getattr(ui, "plan", None))
            if files:
                if okc:
                    ui.verified_files.update(files)
                    auto_done = {"ok": True, "tail": results, "written": written, "milestone": milestone,
                                 "message": "verified by the engine: " + ", ".join(files)}
                else:
                    current_input = step_check.format_failures(fails)
                    ui.log_terminal(current_input, tag="error")
                    existing = [f for f in files if os.path.isfile(os.path.join(ws, f))]
                    if ui._step_writes.get(rel, 0) >= MAX_WRITES_PER_FILE and rel in files and len(existing) == len(files):
                        esc = _escalate_write(ui, goal, step, rel, fails, ui._step_writes[rel])
                        esc.update(tail=results, written=written, milestone=milestone)
                        return esc
        results.append(f"{tname or '?'}: {_shrink(result)}")
        results[:] = results[-3:]
        if auto_done:
            ui.log_terminal(f"✔ Step {step.id} verified by the engine ({', '.join(auto_done['message'].split(': ')[1:])})")
            return auto_done

        if ok and _is_build(clean):
            milestone = "build passed"
        if ok and not verified_before and (_verify_state(ui) or {}).get("ok"):
            milestone = "browser check passed"

        protocol = _protocol_failed(clean, result)
        if protocol:
            protocol_failures += 1
            if compact:
                current_input = "Your last reply was not a usable tool call."
                ui._temp_bump = min(0.3, getattr(ui, "_temp_bump", 0.0) + 0.1)     # a degenerate reply: warmer fresh retry
            else:
                current_input = f"{result}\n\n{PROTOCOL_RECOVERY}"
        else:
            protocol_failures = 0
            ui._temp_bump = 0.0
        step_failures = 0 if ok else (step_failures if bad_note else step_failures + 1)

        if step_failures >= ATTEMPT_FAIL_AFTER:
            return {"ok": False, "reason": f"{step_failures} failed tool calls in a row. Last: {_tail(result, 400)}",
                    "tail": results, "written": written, "milestone": milestone}

        if protocol and free_retries < MAX_FREE_RETRIES:
            free_retries += 1
            calls -= 1                       # a malformed reply did no work
            attempt_no += 1
            ui.log_terminal(f"Protocol failure {protocol_failures} - retrying without "
                            f"spending a step ({free_retries}/{MAX_FREE_RETRIES}).", tag="error")


def _resolve_node_missing(ui, clean: str, result: str) -> str:
    """Node/npm is absent. Ask the user once per attempt instead of letting the model loop on npm."""
    for _ in range(3):
        choice = ui.ask_user("Node.js is not installed",
                             result.split(": ", 1)[-1] + "\n\nInstall it, then press Retry. "
                             "(The agent will not keep retrying on its own.)",
                             ["Retry", "Stop"])
        if choice != "Retry":
            raise RunStopped("Node.js / npm is required but not installed")
        if coder_assist.node_available():
            return execute_tool(clean, ui)
    raise RunStopped("Node.js / npm is still not available")


def _scaffold_if_needed(ui, goal, plan, step) -> dict:
    """React/Vite builds: the harness writes package.json, vite/tsconfig/index.html/main.tsx...
    itself (known-good files). A step that only exists to create them is then complete."""
    ctx = getattr(ui, "design_ctx", None) or {}
    ws = ui.current_workspace_path
    if getattr(ui, "_scaffolded", None) == ws or not coder_assist.wants_react(goal, plan, ctx):
        return {}
    ui._scaffolded = ws
    try:
        created = coder_assist.scaffold_react(ws, goal, plan)
    except Exception as e:                       # never block a run on the scaffold
        ui.log_terminal(f"Scaffold skipped: {e}", tag="error")
        return {}
    if created:
        ui.log_terminal("Project scaffold written by the agent (not the model): " + ", ".join(created))
        ui.refresh_file_tree()
        ui.session_history.append("System: project scaffold already exists: " + ", ".join(created)
                                  + ". Do NOT rewrite these files.")
    return {"created": created}


def _run_step(ui, goal, goal_type, plan, step, context_hints, st, coding_model) -> dict:
    """Run one plan step with up to LOCAL_RETRIES retries. Marks it done or failed.
    Returns {"status", "verify_tail", "changes", "milestone", "attempts"}."""
    step.status = ACTIVE
    ui.chat_history = []                                   # each step starts from a clean chat
    ui.current_step_files = [f.strip() for f in (step.files or []) if f and f.strip()]
    if not isinstance(getattr(ui, "verified_files", None), set):
        ui.verified_files = set()
    ui._step_writes = {}
    sc = _scaffold_if_needed(ui, goal, plan, step) if coder_assist.compact_enabled(llm) else {}
    if sc.get("created") and coder_assist.step_files_exist(ui.current_workspace_path, step.files):
        step.status, step.attempts = DONE, 1
        ui.update_checklist(plan)
        ui.log_ai_result(True, f"{step.id} done: scaffold created by the agent ({', '.join(sc['created'][:6])})")
        return {"status": "done", "verify_tail": "", "attempts": 1, "milestone": "",
                "changes": "scaffold written by the agent: " + ", ".join(sc["created"][:8])}
    bus.set_step(step.id, step.title)
    bus.handoff("planner", "coder", step.id, step.title)
    ui.update_checklist(plan)
    ui.log_ai_status("Running", f"{step.id}: {step.title}")
    ui.session_history.append(f"=== STEP {step.id}: {step.title} ===")
    failure_note, res = "", {}
    for attempt in range(1, LOCAL_RETRIES + 2):
        step.attempts = attempt
        res = _run_attempt(ui, goal, goal_type, plan, step, context_hints, st,
                           coding_model, failure_note)
        if res["ok"]:
            step.status = DONE
            break
        if res.get("no_retry"):                       # engine gates (verification) are not retried locally
            step.status = FAILED
            break
        failure_note = res["reason"]
        if attempt <= LOCAL_RETRIES:
            ui.log_terminal(f"Step {step.id} failed ({res['reason'][:160]}) - "
                            f"local retry {attempt}/{LOCAL_RETRIES}.", tag="error")
        else:
            step.status = FAILED
    changes = (f"wrote {', '.join(res['written'])}" if res.get("written") else "no files written")
    if res.get("message"):
        changes += f"; coder says: {res['message'][:160]}"
    out = {"status": "done" if step.status == DONE else "failed",
           "verify_tail": "\n".join(res.get("tail") or []) or res.get("reason", ""),
           "changes": changes, "milestone": res.get("milestone", ""), "attempts": step.attempts}
    ui.update_checklist(plan)
    ui.log_ai_result(step.status == DONE,
                     f"{step.id} {'done' if step.status == DONE else 'FAILED'}: {step.title}")
    return out


def _vision_pick(cands, need, palette):
    """images.pick hook: let the Vision model choose among the candidate previews (None = use the code score)."""
    import vision
    if not vision.configured():
        return None
    from concurrent.futures import ThreadPoolExecutor
    try:                                       # the 6 previews at once, not one after another
        with ThreadPoolExecutor(max_workers=6) as pool:
            previews = list(pool.map(lambda c: images.http_get(c.preview, {}), cands[:6]))
    except Exception:
        return None
    i = vision.choose(previews, need, palette)
    _vision_pick.last_alt = vision.thread_alt() if i is not None else ""
    _vision_pick.state.alt = _vision_pick.last_alt
    return i


_vision_pick.last_alt = ""
_vision_pick.state = __import__("threading").local()     # per-thread alt: images.process runs needs in parallel


def _fetch_images(ui, limit: int = design_brief.MAX_NEEDS) -> None:
    """ENGINE step before any markup: licensed photos for every image need (or palette SVG art, flagged)."""
    needs = getattr(ui, "image_needs", None) or []
    if not needs or getattr(ui, "image_result", None):
        return
    brief = getattr(ui, "design_brief", None) or design_brief.DEFAULT_BRIEF
    provs = images.enabled_providers()
    ui.log_terminal(f"Images: fetching {len(needs)} photo(s) from "
                    + (", ".join(p.terms.name for p in provs) if provs else "no provider (no key saved)")
                    + ("" if provs else "; generating palette art instead"), tag="tool")
    import vision
    vision.choose.misses = 0                     # a new build: give the vision model a fresh chance
    using_vision = vision.configured()
    if using_vision:
        ui.log_terminal(f"Images: the vision model {vision.target()} checks each photo shows its subject", tag="info")

    def progress(i, n, need):
        what = need.get("item_title") or need.get("query") or need.get("id")
        ui.log_ai_status("Images", f"choosing photo {i} of {n}: {what}"
                         + (" (vision check)" if using_vision and vision.choose.misses < vision.MAX_MISSES else ""))
    try:
        ui.image_result = images.process(ui.current_workspace_path, needs, brief["palette"], provs,
                                         vision=_vision_pick, log=lambda m: ui.log_terminal(m, tag="error"),
                                         limit=limit, progress=progress)
    except Exception as e:                       # never block a build on images
        ui.log_terminal(f"Images: pipeline error ({type(e).__name__}); continuing with palette art", tag="error")
        ui.image_result = images.process(ui.current_workspace_path, needs, brief["palette"], [], limit=limit)
    ui.log_terminal(ui.image_result["report"]
                    + (" (ATTRIBUTION.md written)" if ui.image_result.get("credits") else ""), tag="tool")
    try:                                         # also in the session log, so a run with no photos can be diagnosed
        from monitor import bus
        fb = ui.image_result.get("fallbacks") or []
        bus.emit("validation", "planner", source="tandem", check="images", ok=not fb,
                 output=(ui.image_result["report"] + "; providers: " + (", ".join(p.terms.name for p in provs) or "none")
                         + ("; no photo for: " + ", ".join(f"{n.get('id')} ({n.get('query')})" for n in needs
                                                          if n.get("id") in fb) if fb else ""))[:1500])
    except Exception:
        pass
    _attach_item_images(ui)


def _attach_item_images(ui) -> None:
    """Each content item carries ITS OWN photo (path or link) in the data the Coder copies, so no card shows another
    item's picture and no model has to make up an image URL."""
    content = getattr(ui, "site_content", None)
    if not isinstance(content, dict) or not (getattr(ui, "image_result", None) or {}).get("images"):
        return
    from coding_engine import image_fix
    linked = image_fix.attach(content, getattr(ui, "image_needs", None) or [], ui.image_result)
    if isinstance(linked, dict):
        ui.site_content = linked
        plan = getattr(ui, "plan", None)
        if plan is not None and getattr(plan, "site_content", None) is not None:
            plan.site_content = linked
        n = sum(1 for it in (linked.get("items") or []) if isinstance(it, dict) and it.get("image"))
        if n:
            ui.log_terminal(f"Images: {n} content item(s) linked to their own photo", tag="tool")


def agent_loop(ui, goal: str, goal_type: str, coding_model: str, plan: Plan,
               context_hints: str = "", brainstorming_model: str = ""):
    """Execution phase: the coder works through the plan one step at a time while the
    Planner keeps the plan up to date. Ends when the Planner confirms completion,
    the user stops, or the user declines to continue past a safety limit."""
    run_t0 = time.time()
    ui.verify_state = {"ok": False, "rejections": 0, "errors": [], "built": False}
    ui.require_verification = requires_verification(goal_type)
    ui.written_files = {}
    ui.reactbits_installed = set()
    ctx = getattr(ui, "design_ctx", None) or {}
    if ctx.get("use_rb") and not getattr(plan, "sections", None):
        ui.design_ctx = dict(ctx, use_rb=False)       # nothing planned: no tool, no rules
    ui.plan = plan
    made = handoff.scaffold_dirs(ui.current_workspace_path, getattr(plan, "file_map", None) or [])
    if made:
        ui.log_terminal("Structure: created " + ", ".join(m + "/" for m in made), tag="tool")
    _fetch_images(ui)
    st = RunState()
    every_n = _settings.get().replan_every_n
    since_replan = final_nudges = 0
    last = {"step": "-", "status": "plan created", "changes": "", "verify_tail": ""}
    stopped = None

    try:
        ui.update_checklist(plan)
        while True:
            if ui._stop_requested:
                raise RunStopped("stopped by user")
            enforce_limits(ui, st, only=("max_planner_calls", "max_runtime_min",
                                         "max_consecutive_failures"))

            step = plan.next_runnable()
            if step is None:
                if plan.all_done():
                    if not replan(ui, st, goal, goal_type, plan, "final", last):
                        break                                  # replanning skipped: finish
                    if plan.finished:
                        # The Planner may not finish a build that has not been built and checked.
                        vs = _verify_state(ui) or {}
                        gates = []
                        # The engine builds and verifies (see _run_verify_step); the Coder never runs the
                        # build itself, so an unbuilt project needs the ENGINE step, not a coder step.
                        import buildcheck
                        unbuilt = (buildcheck.is_framework(ui.current_workspace_path)
                                   and not vs.get("built"))
                        if unbuilt or (ui.require_verification and not vs.get("ok")):
                            gates.append(("Verify the result in the browser",
                                          "Engine build (npm run build) + verification at "
                                          "375/768/1024/1440 px. No coder work in this step.",
                                          "the build passes and the browser check reports no errors"))
                        if gates:
                            plan.finished, plan.summary = False, ""
                            for title, instr, check in gates:
                                for kind, text in plan.apply_ops([{"op": "add_step", "step": {
                                        "title": title, "instruction": instr,
                                        "acceptance_check": check}}]):
                                    ui.log_plan_change(
                                        kind, text + " (completion needs a passing build/browser check)")
                            ui.update_checklist(plan)
                    if plan.finished:
                        break
                    if plan.all_done():
                        final_nudges += 1
                        if final_nudges >= MAX_FINAL_NUDGES:
                            ui.log_terminal("Planner did not confirm completion or add work; "
                                            "finishing.", tag="error")
                            break
                    since_replan = 0
                    continue
                # open steps exist but none is runnable (waiting on failed/blocked deps)
                if not replan(ui, st, goal, goal_type, plan, "no step can run (blocked or failed)", last):
                    break
                if plan.next_runnable() is None and not plan.all_done():
                    raise RunStopped("no runnable step and the Planner did not unblock the plan")
                continue

            enforce_limits(ui, st, only=("max_steps",))     # only when a step is about to start
            st.steps_started += 1
            res = _run_step(ui, goal, goal_type, plan, step, context_hints, st, coding_model)
            if res["status"] == "done":                 # a StepDone hook can veto a finished step (your own checks)
                import hooks
                hk = hooks.fire("StepDone", ui.current_workspace_path,
                                {"goal": goal, "step_id": step.id, "step_title": step.title,
                                 "files": list(step.files or [])}, ask=getattr(ui, "ask_user", None),
                                log=lambda m: ui.log_terminal(m, tag="info"))
                if hk.blocked:
                    step.status = FAILED
                    res = dict(res, status="failed", attempts=res.get("attempts") or 1,
                               verify_tail=f"A StepDone hook rejected this step: {hk.reason[:800]}")
                    ui.update_checklist(plan)
                elif hk.context_text():
                    ui.log_terminal("StepDone hook: " + hk.context_text()[:500], tag="info")
            last = {"step": f"{step.id} {step.title}", "status": res["status"]
                    + (f" after {res['attempts']} attempts" if res["status"] == "failed" else ""),
                    "changes": res["changes"], "verify_tail": res["verify_tail"]}
            if res["status"] == "done":
                since_replan += 1
                st.consecutive_failures = 0
            else:
                st.consecutive_failures += 1
            reason = ""
            if res["status"] == "failed":
                step.replans += 1
                reason = f"step {step.id} failed after {res['attempts']} attempts"
            elif res["milestone"]:
                reason = f"milestone: {res['milestone']}"
            elif every_n and since_replan >= every_n:          # 0 (default) = no reviews of clean steps
                reason = f"{since_replan} steps completed since the last review"
            if reason and not plan.all_done():
                if res["status"] == "failed":
                    bus.escalation("coder", "planner", f"{reason}: "
                                   f"{(res['verify_tail'] or '')[-300:]}")
                else:
                    bus.handoff("coder", "planner", step.id, f"review ({reason})")
                replan(ui, st, goal, goal_type, plan, reason, last)
                since_replan = 0
                if step.status == FAILED and plan.get(step.id) and \
                        plan.get(step.id).status == FAILED:
                    # Planner said continue on a failed step: retry it, but not forever.
                    if step.replans >= 3:
                        keep = ui.ask_user(
                            "Step keeps failing",
                            f"{step.id} {step.title} has failed {step.replans} reviews in a row.",
                            ["Keep trying", "Stop"])
                        if keep != "Keep trying":
                            raise RunStopped("step keeps failing")
                    step.status, step.attempts = PENDING, 0

        summary = plan.summary or "Planner confirmed completion"
        ui.log_ai_status("Complete", summary[:160])
        ui.log_terminal(f"\nDone: {summary}", tag="info")
    except RunStopped as e:
        stopped = str(e)
        verified = bool((_verify_state(ui) or {}).get("ok"))
        wrote = len(getattr(ui, "written_files", None) or {})
        c = plan.counts()
        ui.log_terminal(f"\nRun stopped: {stopped}. {c[DONE]} of {plan.live_count()} steps done, "
                        f"{wrote} file(s) written"
                        + ("; last browser check passed.\n" if verified else ".\n"), tag="error")
        ui.log_ai_status("Stopped", f"{stopped} - {c[DONE]}/{plan.live_count()} steps done")
    except Exception as e:
        ui.log_terminal(f"Agent crashed: {type(e).__name__}: {e}", tag="error")
        ui.log_ai_status("Failed", f"{type(e).__name__}: {e}")
    finally:
        try:
            append_session(ui.current_workspace_path, goal, ui.current_turns)
            ui.log_terminal(f"\nSession saved ({len(ui.current_turns) // 2} turns).\n")
        except Exception as e:
            ui.log_terminal(f"Could not save session: {e}", tag="error")
        _eff_report(ui, run_t0)
        try:                                            # Stop hooks: notify only (a finished run cannot be blocked)
            import hooks
            hooks.fire("Stop", ui.current_workspace_path,
                       {"goal": goal, "stopped": bool(stopped), "reason": str(stopped or "")},
                       ask=getattr(ui, "ask_user", None), log=lambda m: ui.log_terminal(m, tag="info"))
        except Exception:
            pass
        ui.set_running(False)


def _eff_report(ui, t0: float) -> dict:
    """Efficiency report: written to .tandem/efficiency.json and shown as one status line."""
    e = dict(_eff(ui))
    e["wall_s"] = round(time.time() - t0, 1)
    e.setdefault("identical_regenerations_rejected", 0)
    wpf = e.get("writes_per_file", {})
    e["rewrites_per_file"] = {k: v - 1 for k, v in wpf.items() if v > 1}
    ph = e.setdefault("phase_s", {})
    ph["build"] = round(max(0.0, e["wall_s"] - ph.get("verify", 0)), 1)
    line = (f"Efficiency: {e.get('calls.coder', 0)} Coder call(s) "
            f"({e.get('tokens_in.coder', 0):,} in / {e.get('tokens_out.coder', 0):,} out), "
            f"{e.get('calls.planner', 0)} Planner, {e.get('reviewer_calls', 0)} Reviewer; "
            f"rewrites {sum(e['rewrites_per_file'].values())}, identical regenerations rejected "
            f"{e['identical_regenerations_rejected']}, engine autofixes {e.get('deterministic_fixes', 0)}; "
            + ", ".join(f"{k} {v:.0f}s" for k, v in (e.get("phase_s") or {}).items())
            + f"; total {e['wall_s']:.0f}s")
    try:
        d = Path(ui.current_workspace_path) / ".tandem"
        d.mkdir(exist_ok=True)
        (d / "efficiency.json").write_text(json.dumps(e, indent=1), encoding="utf-8")
    except OSError:
        pass
    try:
        ui.log_terminal(line, tag="tool")
        if hasattr(ui, "set_status_text"):
            ui.set_status_text(line)
    except Exception:
        pass
    return e


# ══════════════════════════════════════════════════════════════════════════════
#  THREAD ENTRY POINTS
# ══════════════════════════════════════════════════════════════════════════════

def start_planning_thread(ui_delegate, goal: str, goal_type: str,
                          context_hints: str):
    """Brainstorm on a worker thread, then hand the plan back for approval."""
    # Tk access must happen on the main thread, so resolve the role here.
    model = ui_delegate.get_brainstorming_model()

    def task():
        brief = {}
        try:
            plan, brief = generate_plan(ui_delegate, goal, goal_type, context_hints,
                                        model)
        except PlannerFailed as e:
            ui_delegate.show_planner_failure(e.data, e.reason, goal,
                                             goal_type, context_hints)
            return
        except Exception as e:
            ui_delegate.show_planner_failure({}, f"Unexpected Planner error: {e}", goal,
                                             goal_type, context_hints)
            return
        ui_delegate.plan_brief = brief
        ui_delegate.show_plan(plan, goal, goal_type, context_hints, brief)

    threading.Thread(target=task, daemon=True).start()


def start_agent_thread(ui_delegate, goal: str, goal_type: str,
                       plan=None, context_hints: str = ""):
    """Run the approved Plan on a worker thread."""
    # Tk access must happen on the main thread, so resolve both roles here.
    coding_model = ui_delegate.get_coding_model()
    brainstorming_model = ui_delegate.get_brainstorming_model()
    t = threading.Thread(target=agent_loop,
                         args=(ui_delegate, goal, goal_type, coding_model, plan,
                               context_hints, brainstorming_model),
                         daemon=True)
    t.start()
    return t
