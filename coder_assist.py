"""Helpers that make a small local coding model (e.g. qwen2.5-coder 7B) reliable.

A 7B model fails when it is given a 37 KB prompt, asked to hand-write build config, or left
to guess the next action. So for local coders we (1) send a short focused prompt, (2) tell it
exactly which file to write next, (3) create the project scaffold in code, not with the model,
(4) detect looping / cut-off replies, and (5) check Node before any npm command.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import List, Optional, Tuple

# ── Node / npm ────────────────────────────────────────────────────────────────────────────

NODE_CMD_RE = re.compile(r"^\s*(npm|npx|node|pnpm|yarn)(\.cmd)?\b", re.IGNORECASE)

NODE_MISSING_PREFIX = "NODE_MISSING"
NODE_MISSING_MSG = (
    NODE_MISSING_PREFIX + ": Node.js / npm is not installed (or not on PATH) on this machine, so "
    "'{cmd}' cannot run. Do NOT retry npm commands yourself. Install Node.js LTS "
    "(PowerShell: winget install OpenJS.NodeJS.LTS  - or https://nodejs.org), then retry.")


def _node_dirs() -> List[Path]:
    env = os.environ
    dirs = [Path(env.get("ProgramFiles", r"C:\Program Files")) / "nodejs",
            Path(env.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "nodejs",
            Path(env.get("LOCALAPPDATA", "")) / "Programs" / "nodejs",
            Path(env.get("APPDATA", "")) / "npm",
            Path(env.get("NVM_SYMLINK", "")) if env.get("NVM_SYMLINK") else Path("")]
    nvm = env.get("NVM_HOME")
    if nvm and Path(nvm).is_dir():
        dirs += [p for p in Path(nvm).glob("v*") if p.is_dir()]
    return [d for d in dirs if str(d) not in ("", ".")]


def node_available() -> bool:
    """True when `npm` can be run. A fresh install is found even if this process's PATH is stale."""
    if shutil.which("npm"):
        return True
    for d in _node_dirs():
        if (d / "npm.cmd").is_file() or (d / "npm").is_file():
            os.environ["PATH"] = str(d) + os.pathsep + os.environ.get("PATH", "")
            return bool(shutil.which("npm"))
    return False


def needs_node(command: str) -> bool:
    return bool(NODE_CMD_RE.match(command or ""))


# ── tool-call hygiene ─────────────────────────────────────────────────────────────────────

_BAD_PATH_CHARS = set('"<>|?*\n\r\t=')


def valid_path(p: str) -> bool:
    p = (p or "").strip()
    return bool(p) and len(p) <= 200 and not any(c in _BAD_PATH_CHARS for c in p) and ".." not in Path(p).parts


CODE_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/|<!--.*?-->", re.S)
# A model reasoning its way through the file instead of deciding first: the comments say it is changing
# approach, and what it leaves behind is half of each one (build-20261119-224530's BlurText.jsx kept a
# setIsAnimating(prev => prev) no-op under "Let's switch to a pre-rendered approach").
DELIBERATION = re.compile(r"""(?ix) \b (?:
      let'?s \s+ (?: switch | use | try | go \s+ with | just | instead | rewrite )
    | let \s+ me \s+ (?: try | switch | rewrite | just )
    | (?: alternative | another | better | simpler | different ) \s+ approach
    | on \s+ second \s+ thought
    | (?: this | that | it ) \s+ (?: won'?t | doesn'?t | wouldn'?t | can'?t ) \s+ work
    | we \s+ (?: can'?t | cannot | need \s+ to \s+ target | should \s+ probably )
    | i'? (?: ll | m ) \s+ (?: just | instead | going \s+ to | rewriting )
    | actually , | wait , | hmm
    ) \b""")


def commentary_reason(code: str) -> str:
    """'' when the code is final; otherwise an instruction. Catches a reply that THINKS in the file -
    comments weighing one approach against another - because what ships is usually both halves, with the
    abandoned one left dead in the middle."""
    hits = [m.group(0).strip()[:70] for m in CODE_COMMENT.finditer(code or "") if DELIBERATION.search(m.group(0))]
    if len(hits) < 2:
        return ""
    return ("your reply thinks aloud in the file: " + "; ".join(f"'{h}'" for h in hits[:3])
            + ". Those comments mean the code holds an approach you abandoned half-way. Decide the approach "
              "BEFORE you write, then send the finished file: comments may describe what the code does, never "
              "what you considered doing.")


def bad_reply_reason(response: str) -> str:
    """'' when the reply is usable; otherwise a specific instruction for the model. Catches the
    two small-model failures: an endless repeated line, and a reply cut off before its closing }."""
    text = response or ""
    lines = [ln.strip() for ln in text.splitlines() if len(ln.strip()) > 12]
    if lines:
        worst = max(set(lines), key=lines.count)
        if lines.count(worst) >= 8:
            return (f"your reply repeated the same line {lines.count(worst)} times (a loop): "
                    f"'{worst[:60]}'. Write each line ONCE and keep the file under 120 lines.")
    a = text.find("{")
    if a != -1 and text.rfind("}") <= a:
        return ("your reply was cut off before the closing }. Write a SMALLER file (under 120 lines); "
                "split big components into several files, one per reply.")
    return commentary_reason(text)


# ── scaffold done in code (never by the model) ───────────────────────────────────────────

_EXTRA_DEPS = [   # (keyword in goal/plan, package, spec, dev?)
    ("react-router", "react-router-dom", "^6.28.0", False),
    ("framer", "framer-motion", "^11.15.0", False),
    ("lucide", "lucide-react", "^0.460.0", False),
    ("vitest", "vitest", "^2.1.0", True),
]


def detect_stack(goal: str, context_hints: str = "") -> str:
    """'static' | 'framework' | 'unspecified'. Delegates to agent_core so the whole app
    reads the goal the same way ("No React" must never count as asking for React)."""
    try:
        import agent_core
        return agent_core.detect_stack(goal, context_hints)
    except Exception:                                     # agent_core unavailable: be literal
        text = f"{goal or ''}\n{context_hints or ''}"
        if re.search(r"vanilla|plain\s+(?:html|css|js|javascript)|no[\s-]+(?:frameworks?|react)", text, re.I):
            return "static"
        return "framework" if re.search(r"\b(react|vite|tsx)\b", text, re.I) else "unspecified"


def wants_react(goal: str, plan=None, ctx: Optional[dict] = None) -> bool:
    # An explicit "vanilla / no frameworks" goal wins over everything else, including a
    # framework word that only appears because the user ruled it out ("No React").
    if detect_stack(goal) == "static":
        return False
    if (ctx or {}).get("use_rb"):
        return True
    text = (goal or "").lower()
    if plan is not None and hasattr(plan, "steps"):
        text += " " + " ".join((s.title + " " + s.instruction) for s in plan.steps).lower()
    return bool(re.search(r"\b(react|vite|tsx)\b", text))


def scaffold_react(workspace, goal: str, plan=None) -> List[str]:
    """Create package.json, vite/tsconfig/index.html/src/main.tsx/... when missing, then add the
    libraries the spec names. Known-good files, so step 1 never depends on the model."""
    import reactbits as rb
    root = Path(workspace)
    created = rb.ensure_scaffold(root)
    pj = root / "package.json"
    if not pj.is_file():
        return created
    try:
        data = json.loads(pj.read_text(encoding="utf-8"))
    except ValueError:
        return created
    text = (goal or "").lower()
    if plan is not None and hasattr(plan, "steps"):
        text += " " + " ".join((s.title + " " + s.instruction) for s in plan.steps).lower()
    changed = False
    for key, pkg, spec, dev in _EXTRA_DEPS:
        if key in text:
            bucket = data.setdefault("devDependencies" if dev else "dependencies", {})
            if pkg not in data.get("dependencies", {}) and pkg not in data.get("devDependencies", {}):
                bucket[pkg] = spec
                changed = True
    scripts = data.setdefault("scripts", {})
    for name, cmd in (("typecheck", "tsc --noEmit"),) + ((("test", "vitest run"),) if "vitest" in text else ()):
        if name not in scripts:
            scripts[name] = cmd
            changed = True
    if changed:
        pj.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        if "package.json" not in created:
            created.append("package.json (extended)")
    return created


def step_files_exist(workspace, files: List[str]) -> bool:
    root = Path(workspace)
    files = [f.strip() for f in (files or []) if f and f.strip()]
    return bool(files) and all((root / f).is_file() and (root / f).stat().st_size > 0 for f in files)


# ── the compact prompt ──────────────────────────────────────────────────────────────────

def compact_enabled(llm_module) -> bool:
    """Compact prompts for local coders (the 7B-class models); cloud coders keep the full one."""
    try:
        import settings
        mode = str(settings.get().data.get("coder_prompt", "auto")).lower()
        if mode in ("full", "compact"):
            return mode == "compact"
        pid = llm_module.resolve_role("coder")["provider"]
        cfg = llm_module.configs().get(pid)
        return bool(cfg and cfg.local)
    except Exception:
        return False


_FILE_HINTS = {
    ".tsx": "a TypeScript React component: `export default function Name()`, Tailwind classes, import only "
            "files that already exist, no `any`.",
    ".ts": "TypeScript with explicit types; export what other files import.",
    ".css": "CSS: define colour/radius/shadow tokens as variables on :root and in a dark-theme selector; "
            "then use var(--token) everywhere.",
    ".json": "valid JSON only.",
    ".html": "complete HTML5 document with real content.",
    ".md": "short, accurate markdown.",
}

QUALITY_BAR_PLAIN = """QUALITY BAR (premium look):
- Colors and spacing come from CSS custom properties defined in :root in style.css; use var(--name) everywhere. No utility frameworks.
- Semantic class names that say WHAT a thing is (.site-header, .hero, .project-card, .filter-tabs), never Tailwind-style
  utilities (flex, py-20, mt-4, text-center, md:flex-row, space-x-6): there is no Tailwind here, so each would need its own rule.
- Every class used in index.html is defined in style.css. 8px spacing rhythm, content max-width 1200px, one display font + one body font.
- Real <button>/<a> elements with hover and visible :focus-visible states, 44px touch targets. Responsive from 375px, no horizontal scroll.
- Real, specific copy (never lorem ipsum). Image placeholders: a CSS gradient on a div, or a SHORT inline <svg> (under 300 characters). NEVER base64 or data: URIs, never an image file that does not exist.
- HIERARCHY: exactly ONE <h1> on the page (the hero). Section titles are <h2>, card titles <h3>; never skip a level and never
  pick a heading for its size. Size each level ONCE, from the type scale, in ONE rule: a .hero-heading that restates what h1
  already sets is a second source of truth and they drift apart. Body text is the base size; only muted/meta text goes smaller.
- HIERARCHY is spacing too: the gap above a heading is larger than the gap below it, so a title belongs to what follows it.
  Section padding comes from one token, used by every section, so the page has a single rhythm.
- One element, one rule: never style two different things in one selector list (.project-card, .card-body) when only one of
  them is the surface - both get the border and background, and the card renders inside a box inside a box.
- Respect prefers-reduced-motion. Files are COMPLETE: no TODOs, no "add more here" comments.
- When a step ADDS to a file, send ONLY the new code: never resend the whole file with renamed variables. A second copy of a
  script's setup runs every listener again (one click on Add to Cart then counts twice), and markup resent at the end of
  index.html lands after </html>, outside the page."""

WARM_LINE = ("WARM PALETTE: put warm values in :root, e.g. --bg:#1c1410; --surface:#2a1d15; --text:#f3e6d8; "
             "--muted:#c9b8a6; --accent:#d98c3f. Never grey/blue-grey for a warm design.")


def is_plain_web(goal: str) -> bool:
    stack = detect_stack(goal)
    if stack == "static":
        return True
    low = (goal or "").lower()
    return stack != "framework" and bool(
        re.search(r"plain html|index\.html|vanilla|static (site|page)", low))


def compact_tools_block(ui=None) -> str:
    return (
        "HOW TO REPLY - exactly ONE tool call, nothing else.\n"
        "To write a file use this block (raw file content, NO JSON, NO code fences):\n"
        '<<<TOOL write_file path="index.html">>>\n'
        "...the COMPLETE file...\n"
        "<<<END>>>\n"
        "Other tools are ONE line of JSON:\n"
        '{"tool":"read_file","path":"index.html"}\n'
        '{"tool":"run_command","command":"npm run build"}\n'
        '{"tool":"browser_action","action":"navigate","url_or_path":"index.html"}\n'
        '{"tool":"step_done","message":"what you did, 1-2 sentences"}\n'
        "Rules: one tool per reply; write each file once, complete; if every file of the step exists, reply step_done.")


COMPACT_REMINDER = ('Reply with ONE tool call now: a <<<TOOL write_file path="...">>> ... <<<END>>> block, '
                    "or one line of JSON. Nothing else.")


QUALITY_BAR = """QUALITY BAR (premium look):
- Colours, radii and shadows come from design tokens (CSS variables or the Tailwind theme). No raw hex inside components.
- 8px spacing rhythm, max content width 1200px, generous whitespace, clear type hierarchy (one display font, one body font).
- Every interactive element: real <button>/<a>, hover + visible focus state, 44px touch target.
- Responsive from 375px up with no horizontal scroll. Real, specific copy - never lorem ipsum.
- Respect prefers-reduced-motion. Animate transform/opacity only.
- Files are COMPLETE and under ~120 lines each; split a big component into several files."""


def _tree(workspace: str, limit: int = 40) -> str:
    out, root = [], Path(workspace)
    skip = {"node_modules", ".git", "dist", ".tandem", "__pycache__"}
    for p in sorted(root.rglob("*")):
        if p.is_file() and not (set(p.relative_to(root).parts) & skip):
            out.append(f"  {p.relative_to(root).as_posix()} ({p.stat().st_size}b)")
        if len(out) >= limit:
            out.append("  ...")
            break
    return "\n".join(out) or "  (empty)"


def next_action(workspace: str, step) -> Tuple[str, str]:
    """(status lines, NEXT line): the exact next thing to do, computed from disk."""
    root = Path(workspace)
    files = [f.strip() for f in (step.files or []) if f and f.strip()]
    if not files:
        return "", "NEXT: do what the instruction says, then reply step_done."
    rows, missing = [], []
    for f in files:
        p = root / f
        if p.is_file() and p.stat().st_size > 0:
            rows.append(f"  [x] {f} ({p.stat().st_size} bytes)")
        else:
            rows.append(f"  [ ] {f}  <- still to write")
            missing.append(f)
    if missing:
        ext = Path(missing[0]).suffix.lower()
        hint = _FILE_HINTS.get(ext, "")
        return "\n".join(rows), (f"NEXT: write_file path=\"{missing[0]}\" with the COMPLETE file. "
                                 + (f"It is {hint}" if hint else ""))
    return "\n".join(rows), ("NEXT: every file for this step exists. Reply with step_done now "
                             "(only do more if a check below reported an error).")


def build_compact_prompt(ui, goal_type: str, goal: str, plan, step, hints: str, verify_block: str,
                         tools_text: str) -> str:
    ws = ui.current_workspace_path
    plan_lines = []
    if plan is not None and hasattr(plan, "steps"):
        for s in plan.steps:
            mark = {"done": "x", "active": ">", "failed": "!"}.get(str(s.status), " ")
            plan_lines.append(f"  [{mark}] {s.id} {s.title[:70]}")
    status, nxt = next_action(ws, step) if step is not None else ("", "")
    ctx = getattr(ui, "design_ctx", None) or {}
    design = (getattr(ui, "design_system", "") or "").strip()
    installed = sorted(getattr(ui, "reactbits_installed", set()) or [])
    parts = [
        "You are the CODING model. You write code with ONE tool call per reply. "
        "You do exactly the current step - nothing else, no planning.",
        f"GOAL: {goal[:420].strip()}" + (" ..." if len(goal) > 420 else ""),
    ]
    if hints:
        parts.append(f"USER HINTS: {hints[:300]}")
    if plan_lines:
        parts.append("PLAN:\n" + "\n".join(plan_lines))
    if step is not None:
        parts.append(f"CURRENT STEP {step.id}: {step.title}\nInstruction: {step.instruction[:900]}\n"
                     + (f"Acceptance check: {step.acceptance_check[:300]}\n" if step.acceptance_check else "")
                     + (f"FILES FOR THIS STEP:\n{status}\n" if status else "")
                     + nxt)
    if verify_block:
        parts.append(verify_block.strip())
    if goal_type == "Web Design" or ctx.get("use_skill"):
        parts.append(QUALITY_BAR_PLAIN if is_plain_web(goal) else QUALITY_BAR)
        if re.search(r"\bwarm\b", goal or "", re.IGNORECASE):
            parts.append(WARM_LINE)
        if design:
            parts.append("DESIGN SYSTEM (use these exact values):\n" + design[:1400])
    if installed:
        parts.append("INSTALLED REACT BITS (import from src/components/reactbits/<Name>, wrap animated ones in "
                     "<MotionGate fallback={...}>): " + ", ".join(installed))
    parts.append(f"WORKSPACE: {ws}\nFILES NOW:\n{_tree(ws)}")
    parts.append(tools_text)
    return "\n\n".join(parts) + "\n\n"
