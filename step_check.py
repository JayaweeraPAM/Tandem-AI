"""Engine-side acceptance checks. After every write the harness checks the step in CODE; when everything
passes the step is done (no more model calls), when not, the exact failed checks go back to the model."""
from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import List, Tuple

import handoff
import lint
import write_guard

LOCAL_ATTR = {"src", "href", "poster", "data-src"}
COUNT_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}


class _Doc(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags: dict = {}
        self.classes: set = set()
        self.ids: set = set()
        self.refs: List[Tuple[str, str]] = []
        self.buttons = 0
        self.nav_buttons = 0
        self._in_nav = 0
        self.text: List[str] = []
        self.stack: List[str] = []

    def handle_starttag(self, tag, attrs):
        self.tags[tag] = self.tags.get(tag, 0) + 1
        a = dict(attrs)
        for c in (a.get("class") or "").split():
            self.classes.add(c)
        if a.get("id"):
            self.ids.add(a["id"])
        for k, v in attrs:
            if k in LOCAL_ATTR and v:
                self.refs.append((tag, v))
        if tag == "link" and a.get("href"):
            pass
        if tag == "nav":
            self._in_nav += 1
        if tag == "button":
            self.buttons += 1
            if self._in_nav or "nav" in (a.get("class") or "") or "hamburger" in (a.get("id") or "") \
                    or "menu" in (a.get("aria-label") or "").lower():
                self.nav_buttons += 1
        if tag not in ("meta", "link", "img", "br", "hr", "input"):
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if tag == "nav" and self._in_nav:
            self._in_nav -= 1
        if tag in self.stack:
            while self.stack and self.stack.pop() != tag:
                pass

    def handle_data(self, data):
        self.text.append(data)


def _count_hint(text: str, noun: str) -> int:
    m = re.search(rf"\b(\d+|{'|'.join(COUNT_WORDS)})\s+(?:\w+\s+){{0,2}}{noun}", text, re.IGNORECASE)
    if not m:
        return 0
    v = m.group(1).lower()
    return int(v) if v.isdigit() else COUNT_WORDS.get(v, 0)


def check_html(ws: Path, rel: str, spec_text: str) -> List[str]:
    p = ws / rel
    html = p.read_text(encoding="utf-8", errors="replace")
    d = _Doc()
    try:
        d.feed(html)
    except Exception as e:
        return [f"{rel} could not be parsed as HTML ({e})"]
    fails = []
    low = spec_text.lower()
    if d.tags.get("h1", 0) != 1:
        fails.append(f"{rel} needs exactly one <h1>, found {d.tags.get('h1', 0)}")
    for tag, words in (("header", "header"), ("main", "main"), ("footer", "footer"), ("nav", "nav")):
        if re.search(rf"\b{words}\b", low) and not d.tags.get(tag):
            fails.append(f"missing <{tag}>")
    if re.search(r"hamburger|nav button|menu button", low) and not d.nav_buttons:
        # a static guess never overrides the browser: ask the real DOM whether the menu toggle is a <button>
        import verifier
        dom = verifier.dom_eval(ws, rel, "() => { const e = document.querySelector(" + repr(verifier.HAMBURGER_SEL + ", .menu-toggle, .nav-toggle")
                                + "); return e ? e.tagName : ''; }")
        if dom is None or dom != "BUTTON":
            fails.append(f"missing a <button> for the mobile nav (hamburger)"
                         + (f": the toggle in the page is a <{dom.lower()}>" if dom else ""))
    n = _count_hint(spec_text, "cards?")
    if n:
        found = d.tags.get("article", 0) or sum(1 for c in d.classes if "card" in c)
        arts = d.tags.get("article", 0)
        if arts < n and not (found >= n):
            fails.append(f"missing: {n} article cards, found {arts}")
    if re.search(r"\babout\b", low) and "about" not in html.lower():
        fails.append("missing the about section")
    if d.tags.get("h2", 0) == 0 and re.search(r"\bsection", low):
        fails.append("no <h2> section headings found")
    # local references must exist
    for tag, v in d.refs:
        if re.match(r"^(https?:|//|mailto:|tel:|data:|#|javascript:)", v):
            continue
        path_only = v.split("#")[0].split("?")[0].strip()
        if not path_only or path_only.startswith("/") or not re.search(r"\.[A-Za-z0-9]{1,5}$", path_only):
            continue                       # routes like /order or "menu" are links, not files
        target = (ws / path_only).resolve()
        if not target.exists():
            fails.append(f"referenced {v} does not exist (use an inline SVG or CSS gradient for placeholders; "
                         "files named in the plan are written in later steps)" if v.endswith((".css", ".js")) else
                         f"referenced {v} does not exist: use an inline SVG or a CSS gradient instead of an image file")
    # forward references to the plan's own later files are fine; do not fail on those
    fails = [f for f in fails if not (f.startswith("referenced") and ("style.css" in f or "script.js" in f))]
    if re.search(r"lorem ipsum|your text here|placeholder text", html, re.IGNORECASE):
        fails.append("contains lorem ipsum / placeholder copy; write real copy")
    # (a page that styles itself inline and never links style.css is repaired in code: autofix.wire_styles)
    return fails


COVERAGE_CODES = ("css-missing-class", "hamburger", "css-hidden-forever")     # whole-page checks: only once the file is FINAL in the plan


def later_files(plan, step) -> set:
    """Files that a LATER, still-pending step of the plan will write (so this step need not complete them)."""
    if plan is None:
        return set()
    steps = list(getattr(plan, "steps", []) or [])
    try:
        i = next(k for k, s in enumerate(steps) if s is step or s.id == step.id)
    except StopIteration:
        return set()
    return {f.strip() for s in steps[i + 1:] if getattr(s, "status", "pending") not in ("done", "superseded")
            for f in (s.files or []) if f and f.strip()}


def check_css(ws: Path, rel: str, spec_text: str, final: bool = True) -> List[str]:
    css = (ws / rel).read_text(encoding="utf-8", errors="replace")
    fails = []
    if ":root" not in css or not re.search(r"--[\w-]+\s*:", css):
        fails.append(f"{rel} needs CSS custom properties (colors, spacing) defined in :root")
    if "@tailwind" in css or "@apply" in css:
        fails.append("no utility frameworks: write plain CSS classes (no @tailwind / @apply)")
    html = ws / "index.html"
    if final and html.is_file():
        d = _Doc()
        d.feed(html.read_text(encoding="utf-8", errors="replace"))
        undefined = sorted(c for c in d.classes if not re.search(rf"\.{re.escape(c)}(?![\w-])", css))
        if len(undefined) > 3:          # the COMPLETE list: a partial list costs one more full rewrite per round
            fails.append("classes used in index.html but not defined in " + rel + ": " + ", ".join(undefined))
    if re.search(r"warm", spec_text, re.IGNORECASE):
        m = re.search(r"--(?:bg|background|surface)[\w-]*\s*:\s*#([0-9a-fA-F]{6})", css)
        if m:
            r, g, b = (int(m.group(1)[i:i + 2], 16) for i in (0, 2, 4))
            if abs(r - g) < 4 and abs(g - b) < 4:
                fails.append("the 'warm' palette is grey: use warm browns/ambers (red > green > blue) for the background")
    return fails


def check_js(ws: Path, rel: str, spec_text: str) -> List[str]:
    js = (ws / rel).read_text(encoding="utf-8", errors="replace")
    fails = []
    html = ws / "index.html"
    if html.is_file():
        d = _Doc()
        d.feed(html.read_text(encoding="utf-8", errors="replace"))
        for m in re.finditer(r"getElementById\(\s*['\"]([\w-]+)['\"]", js):
            if m.group(1) not in d.ids:
                fails.append(f"{rel} uses #{m.group(1)} but index.html has no element with that id")
    if re.search(r"hamburger|toggle", spec_text, re.IGNORECASE) and "addEventListener" not in js and "onclick" not in js:
        fails.append("the menu toggle has no event listener")
    return fails[:6]


DATA_STEP = re.compile(r"\b(data|array|items?|render\w*|posts?|projects?|products?|articles?|cards?|grid|"
                       r"list(?:ing)?s?|catalog(?:ue)?|entries)\b", re.I)


def check_content_items(js: str, content, spec_text: str) -> List[str]:
    """The Planner wrote the page's items (titles, full text); a script step that builds the data must contain them,
    not an empty array or three invented stand-ins. Matched by title, ignoring case and punctuation."""
    items = (content or {}).get("items") if isinstance(content, dict) else None
    if not isinstance(items, list) or len(items) < 2 or not DATA_STEP.search(spec_text or ""):
        return []
    norm = lambda s: re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()  # noqa: E731
    hay = norm(js)
    titles = [str(i.get("title") or i.get("name") or "") for i in items if isinstance(i, dict)]
    titles = [t for t in titles if len(norm(t)) >= 4]
    if not titles:
        return []
    missing = [t for t in titles if norm(t) not in hay]
    if len(missing) <= len(titles) // 4:                       # a quarter may be reworded; more means not copied
        return []
    return [f"the data has {len(titles) - len(missing)} of the Planner's {len(titles)} items; put ALL of them in "
            f"the data array exactly as given (full text), missing e.g. {', '.join(repr(t) for t in missing[:3])}"]


def check_step(workspace, step, goal: str = "", plan=None) -> Tuple[bool, List[str], List[str]]:
    """(ok, failed checks, files checked). ok only when the step lists files, all exist and every check passes.
    Whole-page coverage checks (every HTML class has a rule, hamburger hidden on desktop) apply only when no later
    pending step of `plan` writes the same file: a 'tokens and reset' step is not asked for the whole stylesheet."""
    ws = Path(workspace)
    files = [f.strip() for f in (step.files or []) if f and f.strip()]
    if not files:
        return False, [], []
    later = later_files(plan, step)
    spec_text = f"{step.title}\n{step.instruction}\n{step.acceptance_check}"
    fails: List[str] = []
    for rel in files:
        p = ws / rel
        if not p.is_file() or p.stat().st_size < write_guard.MIN_CHARS:
            fails.append(f"{rel} is missing or empty")
            continue
        body = p.read_text(encoding="utf-8", errors="replace")
        prob = write_guard.truncation_problem(rel, body)
        if prob:
            fails.append(f"{rel}: {prob}")
            continue
        m = write_guard.PLACEHOLDER_RX.search(body)
        if m:
            fails.append(f"{rel} still contains a placeholder ({m.group(0).strip()!r})")
            continue
        ext = p.suffix.lower()
        mine: List[str] = []
        if ext in (".html", ".htm"):
            mine = check_html(ws, rel, spec_text)
        elif ext == ".css":
            mine = check_css(ws, rel, spec_text, final=rel not in later)
        elif ext == ".js":
            mine = check_js(ws, rel, spec_text)
            mine += check_content_items(body, getattr(plan, "site_content", None), spec_text)
        # the Planner's file map: what this file must provide to / load from the others (only once it is final)
        if rel not in later and getattr(plan, "file_map", None):
            mine += handoff.contract_problems(ws, rel, plan.file_map)
        # every failure names its file, so fixes are routed per file (never a multi-file list to one call)
        fails += [m if m.startswith(rel + ":") else f"{rel}: {m}" for m in mine]
    # cross-file consistency lint (code, no model): only findings that must be fixed in this step's files
    if not fails:
        for f in lint.lint_project(ws):
            if f.sev != "error" or (f.code in COVERAGE_CODES and f.file in later):
                continue
            # a finding CAUSED by this step's file but FIXED in another one (e.g. script.js toggles a class the
            # stylesheet lacks) is part of this step - unless a later step writes that other file anyway
            caused_here = any(f"{sf}:" in f.msg for sf in files)
            if f.file in files or (caused_here and f.file not in later):
                fails.append(f.text())
    return (not fails), fails, files


def format_failures(fails: List[str]) -> str:
    return "CHECK FAILED - fix exactly these and nothing else:\n" + "\n".join(f"- {f}" for f in fails)
